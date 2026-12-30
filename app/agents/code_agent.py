"""
Code Agent – Python Code Generation & Execution.

Uses the LLM to write Python code that solves the user's problem,
then executes it in an isolated subprocess sandbox and returns
both the code and its output.
"""

import logging
import re
from datetime import datetime, timezone

from app.agents.state import AgentState
from app.agents.tools import execute_python
from app.services.llm_service import ollama_service
from app.config import get_settings

logger = logging.getLogger(__name__)

_CODE_GEN_PROMPT = """\
You are an expert Python developer. Write clean, working Python code to solve \
the user's request. The code will be executed in a sandbox.

Rules:
- Use only standard library modules unless pandas or numpy are needed
- Do NOT use input() or any interactive functions
- Print the result(s) clearly using print()
- Keep the code concise and focused

User request: {query}

Write ONLY the Python code, no explanations before or after:
```python
"""

_CODE_EXPLAIN_PROMPT = """\
The user asked: {question}

Python code that was executed:
```python
{code}
```

Execution result:
- Exit code: {exit_code}
- Output: {stdout}
- Errors: {stderr}

Explain what the code does and what the output means in plain English.
Answer:"""


async def code_agent_node(state: AgentState) -> AgentState:
    """
    Code agent node: generate Python code → execute in sandbox → explain result.
    """
    query = state["user_query"]
    settings = get_settings()
    logger.info(f"[Code Agent] Processing: {query[:80]!r}")

    step = {
        "agent": "code_agent",
        "action": "code_generation",
        "result": "",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    try:
        # 1. Generate code with LLM
        gen_result = await ollama_service.generate(
            prompt=_CODE_GEN_PROMPT.format(query=query),
            temperature=0.1,
        )
        raw_code = gen_result["response"].strip()

        # Extract code from markdown fences
        code_match = re.search(r'```(?:python)?\s*(.*?)```', raw_code, re.DOTALL)
        if code_match:
            code = code_match.group(1).strip()
        else:
            code = raw_code.strip()
            # Remove any trailing ``` if generation was cut off
            code = re.sub(r'```$', '', code).strip()

        step["action"] = "code_generation + execution"
        step["result"] = f"Generated {len(code.splitlines())} lines of Python code"

        # 2. Execute in isolated sandbox (fail closed if Docker unavailable)
        meta = state.get("metadata") or {}
        exec_result = await execute_python(
            code=code,
            timeout=120,
            sandbox_dir=settings.SANDBOX_DIR,
            user_id=meta.get("user_id"),
            user_role=meta.get("user_role", "employee"),
        )
        sandbox_mode = exec_result.get("sandbox", "unknown")

        step["result"] += (
            f" | Sandbox: {sandbox_mode} | Exit: {exec_result['exit_code']} | "
            f"Time: {exec_result.get('execution_time_ms', 0)}ms"
        )

        # Audit code execution attempt
        try:
            from app.db.database import async_session
            from app.services.audit_service import audit_service
            async with async_session() as db:
                await audit_service.log(
                    db, user_id=meta.get("user_id"), action="agent_execute_python", resource_type="sandbox",
                    details={"sandbox": sandbox_mode, "success": bool(exec_result.get("success")), "exit_code": exec_result.get("exit_code")},
                )
        except Exception as aud_err:
            logger.warning("[Code Agent] Audit log skipped: %s", aud_err)

        stdout_text = exec_result.get("stdout") or "(no output)"
        stderr_text = exec_result.get("stderr") or exec_result.get("error") or ""

        # 3. Explain result (spotlight untrusted stdout/stderr)
        from app.security.guardrails import guardrails
        wrapped_out, sec_rule = guardrails.spotlight_context([stdout_text[:2000], stderr_text[:500]])
        prompt = _CODE_EXPLAIN_PROMPT.format(
            question=query,
            code=code,
            exit_code=exec_result["exit_code"],
            stdout=f"{sec_rule}\n{wrapped_out}",
            stderr="(included inside spotlighted output above)" if stderr_text else "",
        )
        explain_result = await ollama_service.generate(prompt=prompt, temperature=0.3)
        answer_text = explain_result["response"]

        # Prepend code block and output to the answer
        answer = (
            f"**Generated Code:**\n```python\n{code}\n```\n\n"
            f"**Sandbox:** `{sandbox_mode}`\n\n"
            f"**Output:**\n```\n{stdout_text}\n```\n\n"
            f"**Explanation:**\n{answer_text}"
        )
        if stderr_text:
            answer += f"\n\n**Errors:**\n```\n{stderr_text}\n```"

    except Exception as e:
        logger.error(f"[Code Agent] Error: {e}", exc_info=True)
        answer = f"Code execution failed: {e}"
        step["result"] = f"Error: {e}"

    return {
        **state,
        "final_answer": answer,
        "active_agent": "code_agent",
        "agent_steps": state.get("agent_steps", []) + [step],
    }
