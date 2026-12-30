"""
Data Agent – Tabular Data Analysis + optional Databricks SQL.

Loads CSV, JSON, or Excel files and uses pandas to compute statistics,
or runs SQL against Databricks Delta Lake when configured.
Then has the LLM interpret the results and answer the user's question.
"""

import json
import logging
import re
from datetime import datetime, timezone

from app.agents.state import AgentState
from app.agents.tools import analyze_data, query_databricks
from app.config import get_settings
from app.services.llm_service import ollama_service

logger = logging.getLogger(__name__)

_DATA_PROMPT = """\
You are a data analyst assistant. The user asked a question about some data.

Data summary:
- File: {filename}
- Rows: {rows} | Columns: {columns}
- Column types: {dtypes}
- Missing values: {missing}

Descriptive statistics:
{stats}

Sample rows (first 5):
{sample}

User question: {question}

Provide a clear, insightful answer based on the data above. \
Include specific numbers and observations where relevant.

Answer:"""

_SQL_FROM_NL_PROMPT = """\
Convert the user's question into a single Databricks SQL query.
Return ONLY the SQL, no markdown fences or explanation.

User question: {question}

SQL:"""

_SQL_ANSWER_PROMPT = """\
You are a data analyst. The user asked a question that was answered with SQL.

SQL executed:
{sql}

Columns: {columns}
Row count: {row_count}
Rows (JSON):
{rows}

User question: {question}

Explain the results clearly. Include specific numbers.

Answer:"""

_SQL_HINTS = (
    "select ", " from ", "databricks", "delta lake", "delta table",
    "sql warehouse", "unity catalog", "warehouse",
)


def _wants_databricks(query: str) -> bool:
    q = query.lower()
    return any(hint in q for hint in _SQL_HINTS) or q.strip().startswith(("select", "with ", "show ", "describe "))


def _extract_sql(raw: str) -> str:
    fence = re.search(r"```(?:sql)?\s*(.*?)```", raw, re.DOTALL | re.IGNORECASE)
    if fence:
        return fence.group(1).strip().rstrip(";")
    return raw.strip().rstrip(";")


async def data_agent_node(state: AgentState) -> AgentState:
    """
    Data agent node: local file analysis or Databricks SQL, then LLM interpretation.
    """
    query = state["user_query"]
    file_paths = state.get("file_paths", [])
    settings = get_settings()
    logger.info(f"[Data Agent] Processing: {query[:80]!r}")

    step = {
        "agent": "data_agent",
        "action": "data_analysis",
        "result": "",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    data_extensions = {".csv", ".json", ".xls", ".xlsx"}
    data_file = None
    for fp in file_paths:
        if any(fp.lower().endswith(ext) for ext in data_extensions):
            data_file = fp
            break

    use_databricks = _wants_databricks(query) or (
        not data_file and bool(settings.DATABRICKS_HOST and settings.DATABRICKS_TOKEN)
    )
    meta = state.get("metadata") or {}
    user_role = meta.get("user_role", "employee")
    user_id = meta.get("user_id")

    try:
        if use_databricks and (settings.DATABRICKS_HOST or _wants_databricks(query)):
            answer, step = await _run_databricks(query, step, user_role=user_role)
            if answer is not None:
                return {
                    **state,
                    "final_answer": answer,
                    "active_agent": "data_agent",
                    "agent_steps": state.get("agent_steps", []) + [step],
                }

        if not data_file:
            # Fallback to querying the internal data catalog!
            from app.agents.catalog_tool import get_catalog_context, execute_catalog_query

            catalog_context = await get_catalog_context(user_id=user_id, user_role=user_role)

            # Step 1: Generate SQL for the catalog
            sql_prompt = (
                f"Convert the user's question into a single read-only SELECT SQL query against the internal catalog.\n"
                f"Return ONLY the SQL, no markdown or explanation.\n\n"
                f"{catalog_context}\n\n"
                f"User question: {query}\n\n"
                f"SQL:"
            )

            sql_res = await ollama_service.generate(prompt=sql_prompt, temperature=0.0)
            sql_query = _extract_sql(sql_res["response"])

            step["result"] = f"Generated Catalog SQL: {sql_query}"

            # Step 2: Sanitize & execute SQL
            rows_json = await execute_catalog_query(sql_query, user_role=user_role, user_id=user_id)

            # Step 3: Interpret (spotlight untrusted SQL rows)
            from app.security.guardrails import guardrails
            wrapped_rows, sec_rule = guardrails.spotlight_context([rows_json[:4000]])
            answer_prompt = (
                f"You are a data analyst. The user asked a question that was answered with SQL.\n\n"
                f"{sec_rule}\n"
                f"SQL executed: {sql_query}\n\n"
                f"Rows (JSON): {wrapped_rows}\n\n"
                f"User question: {query}\n\n"
                f"Explain the results clearly.\n\n"
                f"Answer:"
            )

            final_res = await ollama_service.generate(prompt=answer_prompt, temperature=0.2)
            answer = final_res["response"]

            row_count = 0
            try:
                parsed = json.loads(rows_json)
                if isinstance(parsed, list):
                    row_count = len(parsed)
            except (json.JSONDecodeError, TypeError):
                pass
            step["result"] += f" | Retrieved {row_count} rows"
            
            return {
                **state,
                "final_answer": answer,
                "active_agent": "data_agent",
                "agent_steps": state.get("agent_steps", []) + [step],
            }

        data_result = await analyze_data(
            data_file,
            workspace_dir=settings.WORKSPACE_DIR,
            user_id=user_id,
            user_role=user_role,
        )

        if not data_result.get("success"):
            raise RuntimeError(data_result.get("error", "Unknown analysis error"))

        step["result"] = (
            f"Analyzed {data_result['filename']}: "
            f"{data_result['rows']} rows × {len(data_result['columns'])} columns"
        )

        from app.security.guardrails import guardrails
        wrapped_sample, sec_rule = guardrails.spotlight_context([
            json.dumps(data_result["sample"], indent=2, default=str)[:2000]
        ])
        prompt = _DATA_PROMPT.format(
            filename=data_result["filename"],
            rows=data_result["rows"],
            columns=", ".join(data_result["columns"]),
            dtypes=json.dumps(data_result["dtypes"], indent=2, default=str),
            missing=json.dumps(data_result["missing_values"], default=str),
            stats=json.dumps(data_result["stats"], indent=2, default=str)[:3000],
            sample=f"{sec_rule}\n{wrapped_sample}",
            question=query,
        )
        result = await ollama_service.generate(prompt=prompt, temperature=0.2)
        answer = result["response"]

    except Exception as e:
        logger.error(f"[Data Agent] Error: {e}", exc_info=True)
        answer = f"Data analysis failed: {e}"
        step["result"] = f"Error: {e}"

    return {
        **state,
        "final_answer": answer,
        "active_agent": "data_agent",
        "agent_steps": state.get("agent_steps", []) + [step],
    }


async def _run_databricks(query: str, step: dict, user_role: str = "employee") -> tuple[str | None, dict]:
    """
    Try Databricks. Returns (answer, step) if a query was attempted,
    or (None, step) to fall through to local files.
    """
    from app.security.query_sanitizer import query_sanitizer

    sql_candidate = query.strip()
    if not re.match(r"(?is)^(select|with|show|describe)\b", sql_candidate):
        gen = await ollama_service.generate(
            prompt=_SQL_FROM_NL_PROMPT.format(question=query),
            temperature=0.0,
        )
        sql_candidate = _extract_sql(gen["response"])

    check = query_sanitizer.sanitize_sql(sql_candidate, role=user_role)
    if not check.is_safe:
        step["action"] = "databricks_sql (blocked)"
        step["result"] = f"Blocked: {check.blocked_reason}"
        return f"Query blocked by security policy: {check.blocked_reason}", step

    db_result = await query_databricks(sql_candidate, user_role=user_role)
    if not db_result.get("configured", True) and not db_result.get("success"):
        # Not configured — let caller try local files
        step["result"] = db_result.get("error", "Databricks not configured")
        return None, step

    if not db_result.get("success"):
        step["action"] = "databricks_sql"
        step["result"] = f"Databricks error: {db_result.get('error')}"
        return f"Databricks query failed: {db_result.get('error')}", step

    step["action"] = "databricks_sql"
    step["result"] = (
        f"Ran SQL against Databricks ({db_result.get('row_count', 0)} rows)"
    )

    prompt = _SQL_ANSWER_PROMPT.format(
        sql=sql_candidate,
        columns=", ".join(db_result.get("columns") or []),
        row_count=db_result.get("row_count", 0),
        rows=json.dumps(db_result.get("rows", [])[:50], indent=2, default=str)[:4000],
        question=query,
    )
    llm = await ollama_service.generate(prompt=prompt, temperature=0.2)
    return llm["response"], step
