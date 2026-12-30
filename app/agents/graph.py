"""
LangGraph Agent Workflow Graph – Step 3 Assembly.

Assembles all agent nodes and edges into a compiled LangGraph StateGraph.
The graph follows this flow:

    START
      │
      ▼
  [supervisor]  ← classifies intent
      │
      ▼ (conditional routing on state["intent"])
  ┌───┴──────────────────────────────────────────┐
  │  rag_agent │ data_agent │ file_agent │        │
  │  code_agent │ vision_agent │ general_agent │  │
  └──────────────────┬───────────────────────────┘
                     │
                     ▼
               [final_response]  ← packages the final AgentState
                     │
                     ▼
                    END

Public API:
    agent_graph          – compiled LangGraph object
    run_agent_workflow   – async convenience wrapper
"""

import asyncio
import logging
import sqlite3
import threading
from pathlib import Path
from typing import Any

from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.memory import MemorySaver

from app.agents.state import AgentState
from app.agents.supervisor import supervisor_node, route_to_agent
from app.agents.planner import planner_node
from app.agents.rag_agent import rag_agent_node
from app.agents.data_agent import data_agent_node
from app.agents.file_agent import file_agent_node
from app.agents.code_agent import code_agent_node
from app.agents.vision_agent import vision_agent_node
from app.agents.general_agent import general_agent_node

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────
# Final Response Node
# ──────────────────────────────────────────────

async def final_response_node(state: AgentState) -> AgentState:
    """
    Terminal node: logs completion and passes state through unchanged.

    The final_answer in state is what the API layer returns to the user.
    """
    logger.info(
        f"[Graph] Workflow complete | Agent: {state.get('active_agent')} | "
        f"Steps: {len(state.get('agent_steps', []))}"
    )
    return state


# ──────────────────────────────────────────────
# Build & Compile Graph
# ──────────────────────────────────────────────

def _build_checkpointer(db_path: str | None = None):
    """
    Create a persistent SQLite LangGraph checkpointer (survives server restarts)
    that supports both sync (`get_state`/`put`) and async (`ainvoke`/`astream`)
    graph execution safely without binding an aiosqlite handle to a single loop.
    Uses ':memory:' / MemorySaver only when explicitly requested or unavailable.
    """
    from app.config import get_settings
    target = db_path if db_path is not None else get_settings().LANGGRAPH_CHECKPOINT_DB
    if not target or target == ":memory:":
        return MemorySaver(), None
    try:
        from langgraph.checkpoint.sqlite import SqliteSaver

        class _AsyncCompatSqliteSaver(SqliteSaver):
            def __init__(self, conn: sqlite3.Connection):
                super().__init__(conn)
                self._async_lock = threading.RLock()

            def _locked(self, fn, *args, **kwargs):
                with self._async_lock:
                    return fn(*args, **kwargs)

            async def aget(self, config):
                return await asyncio.to_thread(self._locked, self.get, config)

            async def aget_tuple(self, config):
                return await asyncio.to_thread(self._locked, self.get_tuple, config)

            async def alist(self, config, *, filter=None, before=None, limit=None):
                items = await asyncio.to_thread(
                    self._locked,
                    lambda: list(self.list(config, filter=filter, before=before, limit=limit)),
                )
                for item in items:
                    yield item

            async def aput(self, config, checkpoint, metadata, new_versions):
                return await asyncio.to_thread(
                    self._locked, self.put, config, checkpoint, metadata, new_versions
                )

            async def aput_writes(self, config, writes, task_id, task_path=""):
                return await asyncio.to_thread(
                    self._locked, self.put_writes, config, writes, task_id, task_path
                )

            async def adelete_thread(self, thread_id):
                return await asyncio.to_thread(self._locked, self.delete_thread, thread_id)

        resolved = Path(target)
        resolved.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(resolved), check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        saver = _AsyncCompatSqliteSaver(conn)
        saver.setup()
        logger.info("[Graph] Using async-compatible persistent SQLite checkpointer at %s", resolved)
        return saver, conn
    except Exception as exc:
        logger.warning(
            "[Graph] Persistent SQLite checkpointer unavailable (%s); falling back to ephemeral MemorySaver.",
            type(exc).__name__,
        )
        return MemorySaver(), None


_checkpoint_conn: sqlite3.Connection | None = None


def _build_graph(checkpoint_db: str | None = None) -> Any:
    """Construct and compile the LangGraph StateGraph."""
    global _checkpoint_conn
    graph = StateGraph(AgentState)

    # Nodes
    graph.add_node("supervisor", supervisor_node)
    graph.add_node("planner", planner_node)
    graph.add_node("rag_agent", rag_agent_node)
    graph.add_node("data_agent", data_agent_node)
    graph.add_node("file_agent", file_agent_node)
    graph.add_node("code_agent", code_agent_node)
    graph.add_node("vision_agent", vision_agent_node)
    graph.add_node("general_agent", general_agent_node)
    graph.add_node("final_response", final_response_node)

    # Entry point
    graph.add_edge(START, "supervisor")
    
    # Supervisor → Planner
    graph.add_edge("supervisor", "planner")

    # Conditional routing from planner → specialized agent
    graph.add_conditional_edges(
        "planner",
        route_to_agent,
        {
            "rag_agent":    "rag_agent",
            "data_agent":   "data_agent",
            "file_agent":   "file_agent",
            "code_agent":   "code_agent",
            "vision_agent": "vision_agent",
            "general_agent": "general_agent",
        },
    )

    # All agents → final_response → END
    for agent in [
        "rag_agent",
        "data_agent",
        "file_agent",
        "code_agent",
        "vision_agent",
        "general_agent",
    ]:
        graph.add_edge(agent, "final_response")

    graph.add_edge("final_response", END)

    # Use persistent SQLite checkpointer for HITL pauses & restart recovery
    checkpointer, conn = _build_checkpointer(checkpoint_db)
    if checkpoint_db is None:
        _checkpoint_conn = conn
    return graph.compile(
        checkpointer=checkpointer, 
        interrupt_before=["file_agent", "code_agent"]
    )

# Singleton compiled graph (loaded once at import time)
try:
    agent_graph = _build_graph()
    logger.info("[Graph] LangGraph agent workflow compiled successfully")
except Exception as _e:
    logger.error(f"[Graph] Failed to compile agent graph: {_e}")
    agent_graph = None


# ──────────────────────────────────────────────
# Public Workflow Runner
# ──────────────────────────────────────────────

def _initial_state(
    query: str,
    file_paths: list[str] | None,
    images: list[str] | None = None,
    history: list | None = None,
    metadata: dict | None = None,
) -> AgentState:
    return {
        "messages": history or [],
        "user_query": query,
        "intent": "",
        "active_agent": "",
        "agent_steps": [],
        "final_answer": "",
        "file_paths": file_paths or [],
        "images": images or [],
        "plan": [],
        "error": None,
        "metadata": metadata or {},
    }


def _result_from_state(final_state: dict) -> dict:
    return {
        "answer": final_state.get("final_answer", "No answer generated."),
        "intent": final_state.get("intent", "unknown"),
        "active_agent": final_state.get("active_agent", "unknown"),
        "agent_steps": final_state.get("agent_steps", []),
        "error": final_state.get("error"),
        "metadata": final_state.get("metadata", {}),
    }


def _scoped_thread_id(thread_id: str, metadata: dict | None = None) -> str:
    """Bind LangGraph checkpoint thread_id to authenticated owner/tenant to prevent HITL hijacking."""
    meta = metadata or {}
    user_id = str(meta.get("user_id") or "").strip()
    tenant_id = str(meta.get("tenant_id") or "default").strip()
    raw = str(thread_id or "default_thread").strip() or "default_thread"
    if not user_id:
        return f"anon::{tenant_id}::{raw}"
    return f"{tenant_id}::{user_id}::{raw}"


async def run_agent_workflow(
    query: str,
    file_paths: list[str] | None = None,
    images: list[str] | None = None,
    history: list | None = None,
    thread_id: str = "default_thread",
    resume: bool = False,
    metadata: dict | None = None,
) -> dict:
    """
    Run the full multi-agent workflow for a user query with owner-scoped HITL checkpoints.
    """
    if agent_graph is None:
        return {
            "answer": "Agent workflow is unavailable (graph compilation failed).",
            "intent": "error",
            "active_agent": "none",
            "agent_steps": [],
            "error": "Graph not compiled",
            "metadata": {},
            "paused": False,
            "pending_node": None,
        }

    scoped_id = _scoped_thread_id(thread_id, metadata)
    config = {"configurable": {"thread_id": scoped_id}}

    # Boundary 7: attenuate caller capability token before delegating to LangGraph agents
    from app.services.aegis_bridge import aegis_bridge
    if aegis_bridge.enabled and (metadata or {}).get("capability_token"):
        deleg = aegis_bridge.delegate_token(
            str(metadata["capability_token"]),
            agent_id="langgraph_orchestrator",
            ttl_seconds=300,
        )
        if deleg.get("decision") == "BLOCK" or not deleg.get("token"):
            return {
                "answer": deleg.get("reason") or "Agent delegation denied by AEGIS.",
                "intent": "error",
                "active_agent": "none",
                "agent_steps": [],
                "error": deleg.get("reason") or "Delegation denied",
                "metadata": {},
                "paused": False,
                "pending_node": None,
            }
        metadata = {**metadata, "capability_token": deleg["token"]}

    if resume:
        existing = agent_graph.get_state(config)
        owner_id = ((existing.values or {}).get("metadata") or {}).get("user_id") if existing else None
        caller_id = (metadata or {}).get("user_id")
        if not existing or not existing.next:
            return {
                "answer": "No pending approval checkpoint found for this thread.",
                "intent": "error",
                "active_agent": "none",
                "agent_steps": [],
                "error": "No pending checkpoint",
                "metadata": {},
                "paused": False,
                "pending_node": None,
            }
        if owner_id and caller_id and owner_id != caller_id:
            return {
                "answer": "Access denied: you do not own this approval thread.",
                "intent": "error",
                "active_agent": "none",
                "agent_steps": [],
                "error": "Thread ownership mismatch",
                "metadata": {},
                "paused": False,
                "pending_node": None,
            }

    input_data = None if resume else _initial_state(query, file_paths, images, history, metadata=metadata)

    try:
        logger.info(f"[Workflow] Starting for query: {query[:80]!r} (thread={scoped_id})")
        final_state = await agent_graph.ainvoke(input_data, config=config)
        snapshot = agent_graph.get_state(config)
        if snapshot and snapshot.next:
            pending = snapshot.next[0]
            res = _result_from_state(final_state)
            res["paused"] = True
            res["pending_node"] = pending
            res["answer"] = res["answer"] or f"Paused for user approval before {pending} executes."
            return res
        res = _result_from_state(final_state)
        res["paused"] = False
        res["pending_node"] = None
        return res
    except Exception as e:
        logger.error(f"[Workflow] Execution failed: {e}", exc_info=True)
        return {
            "answer": f"Agent workflow encountered an error: {e}",
            "intent": "error",
            "active_agent": "none",
            "agent_steps": [],
            "error": str(e),
            "metadata": {},
            "paused": False,
            "pending_node": None,
        }


async def stream_agent_workflow(
    query: str,
    file_paths: list[str] | None = None,
    images: list[str] | None = None,
    history: list | None = None,
    thread_id: str = "default_thread",
    resume: bool = False,
    metadata: dict | None = None,
):
    """
    Stream graph node updates as they complete.
    Supports owner-scoped Human-in-the-loop (HITL) pause and resume.
    """
    if agent_graph is None:
        yield {
            "type": "error",
            "error": "Graph not compiled",
            "done": True,
        }
        return

    seen_steps = 0
    last_state: dict = {}
    scoped_id = _scoped_thread_id(thread_id, metadata)
    config = {"configurable": {"thread_id": scoped_id}}

    # Boundary 7: attenuate caller capability token before delegating to LangGraph agents
    from app.services.aegis_bridge import aegis_bridge
    if aegis_bridge.enabled and (metadata or {}).get("capability_token"):
        deleg = aegis_bridge.delegate_token(
            str(metadata["capability_token"]),
            agent_id="langgraph_orchestrator",
            ttl_seconds=300,
        )
        if deleg.get("decision") == "BLOCK" or not deleg.get("token"):
            yield {"type": "error", "error": deleg.get("reason") or "Agent delegation denied by AEGIS.", "done": True}
            return
        metadata = {**metadata, "capability_token": deleg["token"]}

    try:
        if resume:
            existing = agent_graph.get_state(config)
            owner_id = ((existing.values or {}).get("metadata") or {}).get("user_id") if existing else None
            caller_id = (metadata or {}).get("user_id")
            if not existing or not existing.next:
                yield {"type": "error", "error": "No pending approval checkpoint found for this thread.", "done": True}
                return
            if owner_id and caller_id and owner_id != caller_id:
                yield {"type": "error", "error": "Access denied: you do not own this approval thread.", "done": True}
                return
            seen_steps = len((existing.values or {}).get("agent_steps") or [])
            input_data = None
        else:
            input_data = _initial_state(query, file_paths, images, history, metadata=metadata)

        async for update in agent_graph.astream(input_data, config=config):
            for _node, node_state in update.items():
                if not isinstance(node_state, dict):
                    continue
                last_state = {**last_state, **node_state}
                steps = node_state.get("agent_steps") or last_state.get("agent_steps") or []
                while seen_steps < len(steps):
                    yield {"type": "step", "step": steps[seen_steps]}
                    seen_steps += 1

        # Check if the graph paused (HITL)
        state = agent_graph.get_state(config)
        if state.next:
            pending = state.next[0]
            logger.info(f"[Workflow] Paused before executing: {pending}")
            yield {
                "type": "paused",
                "pending_node": pending,
                "message": f"Paused for user approval before {pending} executes.",
                "done": False,
            }
            return

        result = _result_from_state(last_state)
        yield {
            "type": "answer",
            "answer": result["answer"],
            "intent": result["intent"],
            "active_agent": result["active_agent"],
            "metadata": result.get("metadata", {}),
            "done": True,
            "error": result.get("error"),
        }
    except Exception as e:
        logger.error("[Workflow] Stream failed: %s", e, exc_info=True)
        yield {"type": "error", "error": str(e), "done": True}
