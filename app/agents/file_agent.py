"""
File Agent – Local File System Operations.

Handles reading, writing, and listing files within the project workspace.
Provides the LLM with file content to answer questions or instructs it
to compose file content for write operations.
"""

import logging
from datetime import datetime, timezone

from app.agents.state import AgentState
from app.agents.tools import read_file, write_file, list_files
from app.services.llm_service import ollama_service
from app.config import get_settings

logger = logging.getLogger(__name__)

_FILE_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read the text content of a file",
            "parameters": {
                "type": "object",
                "properties": {
                    "file_path": {
                        "type": "string",
                        "description": "The path to the file to read"
                    }
                },
                "required": ["file_path"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Write text content to a file",
            "parameters": {
                "type": "object",
                "properties": {
                    "file_path": {
                        "type": "string",
                        "description": "The path to write the file to"
                    },
                    "content": {
                        "type": "string",
                        "description": "The text content to write"
                    }
                },
                "required": ["file_path", "content"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "List files and directories in a path",
            "parameters": {
                "type": "object",
                "properties": {
                    "directory": {
                        "type": "string",
                        "description": "The directory path to list (default: current directory)"
                    }
                }
            }
        }
    }
]

_FILE_ANSWER_PROMPT = """\
The user asked: {question}

File operation result:
{result}

Provide a helpful summary of what was found/done.
Answer:"""


async def file_agent_node(state: AgentState) -> AgentState:
    """
    File agent node: parse operation intent → execute file tool → summarize result.
    """
    query = state["user_query"]
    settings = get_settings()
    workspace = settings.WORKSPACE_DIR
    meta = state.get("metadata") or {}
    user_id = meta.get("user_id")
    user_role = meta.get("user_role", "employee")

    logger.info(f"[File Agent] Processing: {query[:80]!r}")

    step = {
        "agent": "file_agent",
        "action": "file_operation",
        "result": "",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    try:
        # 1. Provide tools to LLM
        prompt = f"The user asked: {query}\nDecide which file operation to perform (if any) and call the appropriate tool."
        
        intent_result = await ollama_service.generate(
            prompt=prompt,
            temperature=0.0,
            tools=_FILE_TOOLS
        )
        
        tool_calls = intent_result.get("tool_calls", [])
        
        operation = "unknown"
        result_text = "No file operation was performed."
        
        if tool_calls:
            # For simplicity, execute the first tool call requested
            tool_call = tool_calls[0]
            func_name = tool_call.get("function", {}).get("name", "")
            args = tool_call.get("function", {}).get("arguments", {})
            
            logger.info(f"[File Agent] Tool Call: {func_name} with args {args}")
            
            if func_name == "list_files":
                dir_path = args.get("directory") or args.get("path") or "."
                tool_result = await list_files(
                    dir_path, workspace_dir=workspace, user_id=user_id, user_role=user_role
                )
                if tool_result.get("success"):
                    entries = tool_result.get("entries", [])
                    result_text = f"Directory '{dir_path}' contains {len(entries)} items:\n"
                    result_text += "\n".join(
                        f"  {'📁' if e['type'] == 'directory' else '📄'} {e['name']}"
                        + (f" ({e.get('size_bytes', 0)} bytes)" if e['type'] == 'file' else "")
                        for e in entries
                    )
                else:
                    result_text = f"Error: {tool_result.get('error')}"
                step["action"] = f"list_files({dir_path})"

            elif func_name == "read_file":
                path = args.get("file_path") or args.get("path") or ""
                if not path:
                    result_text = "Error: file_path is required"
                else:
                    tool_result = await read_file(
                        path, workspace_dir=workspace, user_id=user_id, user_role=user_role
                    )
                    if tool_result.get("success"):
                        result_text = f"File: {tool_result['path']} ({tool_result['size_bytes']} bytes)\n\n"
                        result_text += tool_result["content"]
                    else:
                        result_text = f"Error: {tool_result.get('error')}"
                step["action"] = f"read_file({path})"

            elif func_name == "write_file":
                path = args.get("file_path") or args.get("path") or "output.txt"
                content = args.get("content", "")
                tool_result = await write_file(
                    path, content, workspace_dir=workspace, user_id=user_id, user_role=user_role
                )
                if tool_result.get("success"):
                    result_text = f"File written successfully: {tool_result['path']} ({tool_result['size_bytes']} bytes)"
                else:
                    result_text = f"Error: {tool_result.get('error')}"
                try:
                    from app.db.database import async_session
                    from app.services.audit_service import audit_service
                    async with async_session() as db:
                        await audit_service.log(
                            db, user_id=user_id, action="agent_write_file", resource_type="file",
                            resource_id=path[:200],
                            details={"success": bool(tool_result.get("success")), "bytes": tool_result.get("size_bytes", 0)},
                        )
                except Exception as aud_err:
                    logger.warning("[File Agent] Audit log skipped: %s", aud_err)
                step["action"] = f"write_file({path})"
                
            else:
                result_text = f"Unknown tool requested: {func_name}"
                step["action"] = f"unknown_tool({func_name})"
        else:
            # LLM didn't call a tool, maybe it just answered
            result_text = intent_result.get("response", "No operation needed.")
            step["action"] = "no_operation"

        step["result"] = result_text[:300]

        # 3. Generate LLM summary (spotlight untrusted file content against indirect injection)
        from app.security.guardrails import guardrails
        wrapped_res, sec_rule = guardrails.spotlight_context([result_text[:3000]])
        prompt = _FILE_ANSWER_PROMPT.format(question=query, result=f"{sec_rule}\n{wrapped_res}")
        llm_result = await ollama_service.generate(prompt=prompt, temperature=0.3)
        answer = llm_result["response"]

    except Exception as e:
        logger.error(f"[File Agent] Error: {e}", exc_info=True)
        answer = f"File operation failed: {e}"
        step["result"] = f"Error: {e}"

    return {
        **state,
        "final_answer": answer,
        "active_agent": "file_agent",
        "agent_steps": state.get("agent_steps", []) + [step],
    }
