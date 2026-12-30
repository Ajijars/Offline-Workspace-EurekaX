"""
RAG Service – Retrieval-Augmented Generation orchestration.

Ties together document ingestion, chunking, embeddings, vector search,
and LLM generation into a complete RAG pipeline.

Pipeline:
    Ingest:  File → Extract Text → Chunk → Embed → Store in Qdrant
    Query:   Question → Embed → Search Qdrant → Build Context → LLM → Answer
"""

import json
import logging
import time
from typing import AsyncGenerator

from langchain_text_splitters import RecursiveCharacterTextSplitter

from app.config import get_settings
from app.services.document_service import document_service
from app.services.embedding_service import embedding_service
from app.services.vector_service import vector_service
from app.services.llm_service import ollama_service

logger = logging.getLogger(__name__)


class RAGService:
    """
    Orchestrates the full RAG pipeline.
    
    Coordinates between document, embedding, vector, and LLM services
    to provide document-grounded question answering.
    """

    def __init__(self):
        settings = get_settings()
        self.text_splitter = RecursiveCharacterTextSplitter(
            chunk_size=settings.CHUNK_SIZE,
            chunk_overlap=settings.CHUNK_OVERLAP,
            length_function=len,
            separators=["\n\n", "\n", ". ", " ", ""]
        )
        self.default_top_k = settings.RAG_TOP_K

    # ──────────────────────────────────────────────
    # Document Ingestion Pipeline
    # ──────────────────────────────────────────────

    async def ingest_document(
        self,
        file,
        *,
        owner_id: str = "",
        visibility: str = "private",
        allowed_roles: list[str] | None = None,
        tenant_id: str = "default",
        expected_sha256: str | None = None,
    ) -> dict:
        """
        Full document ingestion pipeline:
        1. Stream upload in bounded chunks & extract text from disk
        2. Split into chunks using LangChain
        3. Generate embeddings with BGE-small
        4. Store in Qdrant vector database

        Rejected or failed uploads never leave orphaned files on disk and never
        reach embedding or vector-store ingestion.

        Args:
            file: FastAPI UploadFile object

        Returns:
            Dict with doc_id, filename, chunk_count, status
        """
        start_time = time.time()

        # Step 1: Stream, verify size/checksum, and extract text
        logger.info(f"[RAG Ingest] Step 1: Extracting text from {file.filename}")
        doc_result = await document_service.process_file(
            file, expected_sha256=expected_sha256
        )

        content_sha256 = (doc_result.metadata or {}).get("sha256", "")

        try:
            # Per-owner, per-tenant content-hash deduplication
            if owner_id and content_sha256:
                existing = await vector_service.find_document_by_sha256(
                    content_sha256, owner_id=owner_id, tenant_id=tenant_id
                )
                if existing:
                    document_service.delete_file(doc_result.doc_id)
                    elapsed = time.time() - start_time
                    logger.info(
                        f"[RAG Ingest] Duplicate skipped: {doc_result.filename} "
                        f"(matches {existing['doc_id']} for owner={owner_id})"
                    )
                    return {
                        "doc_id": existing["doc_id"],
                        "filename": existing.get("filename") or doc_result.filename,
                        "chunk_count": existing.get("total_chunks", 0),
                        "page_count": doc_result.page_count,
                        "file_type": existing.get("file_type") or doc_result.file_type,
                        "processing_time_ms": round(elapsed * 1000, 2),
                        "status": "duplicate",
                    }

            if not doc_result.text.strip():
                raise ValueError(f"No text could be extracted from {file.filename}")

            # Step 2: Split into chunks
            logger.info(f"[RAG Ingest] Step 2: Splitting into chunks")
            chunks = self.text_splitter.split_text(doc_result.text)

            if not chunks:
                raise ValueError(f"Document produced 0 chunks after splitting")

            logger.info(f"  → {len(chunks)} chunks created")

            # Step 3: Generate embeddings
            logger.info(f"[RAG Ingest] Step 3: Generating embeddings")
            vectors = embedding_service.embed_texts(chunks)
            sparse_vectors = embedding_service.embed_sparse_texts(chunks)
            logger.info(f"  → {len(vectors)} dense and sparse embeddings generated")

            # Step 4: Store in Qdrant
            logger.info(f"[RAG Ingest] Step 4: Storing in Qdrant")
            points_stored = await vector_service.upsert_chunks(
                doc_id=doc_result.doc_id,
                chunks=chunks,
                vectors=vectors,
                sparse_vectors=sparse_vectors,
                metadata={
                    "filename": doc_result.filename,
                    "file_type": doc_result.file_type,
                    "file_path": doc_result.metadata.get("saved_path", ""),
                    "page_count": doc_result.page_count,
                    "content_sha256": content_sha256,
                },
                owner_id=owner_id,
                visibility=visibility,
                allowed_roles=allowed_roles,
                tenant_id=tenant_id,
            )
        except BaseException:
            # Clean up saved upload file if any downstream ingestion step fails
            try:
                document_service.delete_file(doc_result.doc_id)
            except Exception as cleanup_err:
                logger.warning(f"[RAG Ingest] Cleanup failed for {doc_result.doc_id}: {cleanup_err}")
            raise

        elapsed = time.time() - start_time
        logger.info(
            f"[RAG Ingest] Complete: {doc_result.filename} → "
            f"{points_stored} chunks in {elapsed:.2f}s"
        )

        return {
            "doc_id": doc_result.doc_id,
            "filename": doc_result.filename,
            "chunk_count": points_stored,
            "page_count": doc_result.page_count,
            "file_type": doc_result.file_type,
            "processing_time_ms": round(elapsed * 1000, 2),
            "status": "indexed"
        }

    # ──────────────────────────────────────────────
    # RAG Query Pipeline
    # ──────────────────────────────────────────────

    async def query(
        self,
        question: str,
        top_k: int | None = None,
        model: str | None = None,
        temperature: float = 0.7,
        conversation_history: list[dict] | None = None,
        *,
        user_id: str | None = None,
        user_role: str = "employee",
        tenant_id: str = "default",
    ) -> dict:
        """
        RAG query pipeline (non-streaming):
        1. Embed the question
        2. Search Qdrant for similar chunks
        3. Build context-augmented prompt
        4. Generate answer with Ollama

        Returns:
            Dict with answer, sources, model, timing
        """
        start_time = time.time()
        top_k = top_k or self.default_top_k

        # Step 1: Embed query (Dense + Sparse)
        query_vector = embedding_service.embed_query(question)
        sparse_query_vector = embedding_service.embed_sparse_query(question)

        # Step 2: Search for relevant chunks (fetch wider pool when CPU reranker enabled)
        settings = get_settings()
        fetch_k = (
            max(top_k, top_k * max(1, settings.RAG_RERANK_CANDIDATE_FACTOR))
            if settings.RAG_RERANK_ENABLED
            else top_k
        )
        search_results = await vector_service.search(
            query_vector=query_vector,
            sparse_query_vector=sparse_query_vector,
            top_k=fetch_k,
            user_id=user_id,
            user_role=user_role,
            tenant_id=tenant_id,
        )

        if not search_results:
            return {
                "answer": "I couldn't find any relevant information in the indexed documents. "
                          "Please upload documents first or try rephrasing your question.",
                "sources": [],
                "model": model or "",
                "total_duration_ms": round((time.time() - start_time) * 1000, 2),
            }

        # Step 3: Sanitize retrieved chunks for indirect prompt injection BEFORE reranking/prompting
        from app.security.guardrails import guardrails
        from app.services.aegis_bridge import aegis_bridge
        from app.services.reranker_service import reranker_service
        safe_results, _flags = guardrails.sanitize_context_chunks(search_results)
        if safe_results and aegis_bridge.enabled:
            payload_chunks = [
                {"chunk_id": str(i), "text": str(c.get("chunk_text") or c.get("text") or "")}
                for i, c in enumerate(safe_results)
            ]
            aegis_ctx = aegis_bridge.inspect_context(
                payload_chunks, session_id=f"rag:{user_id or 'anon'}",
                user_id=user_id or "anon", user_role=user_role,
            )
            safe_ids = {str(ch.get("chunk_id")) for ch in (aegis_ctx.get("safe_chunks") or [])}
            safe_results = [c for i, c in enumerate(safe_results) if str(i) in safe_ids]
        if not safe_results:
            return {
                "answer": "Retrieved document sections were blocked because they contained suspicious embedded instructions.",
                "sources": [],
                "model": model or "",
                "total_duration_ms": round((time.time() - start_time) * 1000, 2),
            }
        safe_results = reranker_service.rerank(question, safe_results, top_k=top_k)

        context_prompt = self._build_rag_prompt(question, safe_results, conversation_history)

        # Step 4: Generate answer with LLM
        result = await ollama_service.generate(
            prompt=context_prompt,
            model=model,
            temperature=temperature,
        )

        elapsed = time.time() - start_time

        return {
            "answer": result["response"],
            "sources": safe_results,
            "model": result["model"],
            "total_duration_ms": round(elapsed * 1000, 2),
            "tokens_per_second": result.get("tokens_per_second"),
        }

    async def query_stream(
        self,
        question: str,
        top_k: int | None = None,
        model: str | None = None,
        temperature: float = 0.7,
        conversation_history: list[dict] | None = None,
        *,
        user_id: str | None = None,
        user_role: str = "employee",
        tenant_id: str = "default",
    ) -> AsyncGenerator[str, None]:
        """
        RAG query pipeline with streaming response.

        First yields the sources, then streams the LLM answer token-by-token.
        """
        top_k = top_k or self.default_top_k

        # Step 1: Embed query
        query_vector = embedding_service.embed_query(question)
        sparse_query_vector = embedding_service.embed_sparse_query(question)

        # Step 2: Search for relevant chunks (fetch wider pool when CPU reranker enabled)
        settings = get_settings()
        fetch_k = (
            max(top_k, top_k * max(1, settings.RAG_RERANK_CANDIDATE_FACTOR))
            if settings.RAG_RERANK_ENABLED
            else top_k
        )
        search_results = await vector_service.search(
            query_vector=query_vector,
            sparse_query_vector=sparse_query_vector,
            top_k=fetch_k,
            user_id=user_id,
            user_role=user_role,
            tenant_id=tenant_id,
        )

        if not search_results:
            yield json.dumps({
                "type": "sources",
                "sources": [],
                "done": False,
            })
            yield json.dumps({
                "content": "I couldn't find any relevant information in the indexed documents. "
                           "Please upload documents first or try rephrasing your question.",
                "done": True,
            })
            return

        # Step 3: Sanitize & quarantine BEFORE reranking/yielding sources so raw injected chunks
        # never reach clients and [Source i] citation indices match the emitted list 1:1.
        from app.security.guardrails import StreamingPIIRedactor, guardrails
        from app.services.aegis_bridge import aegis_bridge
        from app.services.reranker_service import reranker_service
        safe_results, flags = guardrails.sanitize_context_chunks(search_results)
        if safe_results and aegis_bridge.enabled:
            payload_chunks = [
                {"chunk_id": str(i), "text": str(c.get("chunk_text") or c.get("text") or "")}
                for i, c in enumerate(safe_results)
            ]
            aegis_ctx = aegis_bridge.inspect_context(
                payload_chunks, session_id=f"rag:{user_id or 'anon'}",
                user_id=user_id or "anon", user_role=user_role,
            )
            if aegis_ctx.get("quarantined_chunks"):
                flags = list(flags) + list(aegis_ctx["quarantined_chunks"])
            safe_ids = {str(ch.get("chunk_id")) for ch in (aegis_ctx.get("safe_chunks") or [])}
            safe_results = [c for i, c in enumerate(safe_results) if str(i) in safe_ids]
        if flags:
            yield json.dumps({
                "type": "security_warning",
                "flagged_chunks": len(flags),
                "done": False,
            })
        if safe_results:
            safe_results = reranker_service.rerank(question, safe_results, top_k=top_k)
        yield json.dumps({
            "type": "sources",
            "sources": safe_results,
            "done": False,
        })
        if not safe_results:
            yield json.dumps({
                "content": "Retrieved document sections were blocked because they contained suspicious embedded instructions.",
                "done": True,
            })
            return

        context_prompt = self._build_rag_prompt(question, safe_results, conversation_history)

        # Step 4: Stream answer from LLM with bounded streaming PII redaction.
        # Fail closed on malformed/partial JSON frames — NEVER pass unvalidated raw chunks through.
        redactor = StreamingPIIRedactor(role=user_role)
        done_seen = False
        async for raw_chunk in ollama_service.generate_stream(
            prompt=context_prompt,
            model=model,
            temperature=temperature,
        ):
            if isinstance(raw_chunk, dict):
                parsed = dict(raw_chunk)
            elif isinstance(raw_chunk, str):
                try:
                    parsed = json.loads(raw_chunk)
                except json.JSONDecodeError:
                    if raw_chunk.lstrip().startswith("{"):
                        logger.warning("[RAG Stream] Dropping malformed/partial JSON frame to prevent unvalidated leakage")
                        continue
                    safe_plain = redactor.feed(raw_chunk)
                    if safe_plain:
                        yield json.dumps({"content": safe_plain, "done": False})
                    continue
                if not isinstance(parsed, dict):
                    continue
            else:
                continue
            if parsed.get("error"):
                redactor.flush()
                yield json.dumps(parsed)
                return
            tok = parsed.get("content", "")
            done = bool(parsed.get("done"))
            safe_tok = redactor.feed(str(tok)) if tok else ""
            if done:
                safe_tok += redactor.flush()
                done_seen = True
            parsed["content"] = safe_tok
            if redactor.redacted and done:
                parsed["redacted"] = True
            yield json.dumps(parsed)

        if not done_seen:
            tail = redactor.flush()
            yield json.dumps({
                "content": tail,
                "done": True,
                "interrupted": True,
                **({"redacted": True} if redactor.redacted else {}),
            })

    # ──────────────────────────────────────────────
    # Document Management (ACL-Enforced)
    # ──────────────────────────────────────────────

    async def delete_document(
        self,
        doc_id: str,
        *,
        user_id: str | None = None,
        user_role: str = "employee",
    ) -> bool:
        """Delete a document from vector store and disk (owner or admin only)."""
        meta = await vector_service.get_document_metadata(doc_id)
        if not meta:
            return False
        if user_role != "admin" and (not user_id or meta.get("owner_id") != user_id):
            raise PermissionError("You do not have permission to delete this document")
        vector_deleted = await vector_service.delete_document(doc_id)
        file_deleted = document_service.delete_file(doc_id)
        return vector_deleted or file_deleted

    async def list_documents(
        self,
        *,
        user_id: str | None = None,
        user_role: str = "employee",
        tenant_id: str = "default",
    ) -> list[dict]:
        """List indexed documents accessible to the caller."""
        return await vector_service.list_documents(
            user_id=user_id, user_role=user_role, tenant_id=tenant_id
        )

    async def get_stats(
        self,
        *,
        user_id: str | None = None,
        user_role: str = "employee",
        tenant_id: str = "default",
    ) -> dict:
        """Get RAG pipeline statistics scoped to documents visible to the caller."""
        collection_info = await vector_service.get_collection_info()
        documents = await vector_service.list_documents(
            user_id=user_id, user_role=user_role, tenant_id=tenant_id
        )
        if user_role != "admin":
            collection_info = {
                "name": collection_info.get("name", ""),
                "status": collection_info.get("status", "unknown"),
                "accessible_chunks": sum(d.get("chunk_count", 0) for d in documents),
            }
        return {
            "collection": collection_info,
            "document_count": len(documents),
            "embedding_model": embedding_service.model_name,
            "embedding_loaded": embedding_service.is_loaded,
        }

    # ──────────────────────────────────────────────
    # Helpers
    # ──────────────────────────────────────────────

    def _build_rag_prompt(self, question: str, sources: list[dict], history: list[dict] | None = None) -> str:
        """
        Build a context-augmented prompt for RAG.

        Formats retrieved chunks into a structured context block
        that the LLM can use to generate a grounded answer.
        """
        context_parts = []
        for i, source in enumerate(sources, 1):
            filename = source.get("filename", "unknown")
            score = source.get("score", 0)
            text = source.get("chunk_text", "")
            context_parts.append(
                f"[Source {i} - {filename} (relevance: {score})]:\n{text}"
            )

        from app.security.guardrails import guardrails
        wrapped_context, security_rule = guardrails.spotlight_context(context_parts)

        history_block = ""
        if history:
            history_parts = []
            for msg in history:
                role_raw = str(msg.get("role", "")).lower().strip()
                if role_raw not in ("user", "assistant"):
                    continue
                content = str(msg.get("content", "")).strip()
                if content:
                    history_parts.append(f"{role_raw.capitalize()}: {content[:2000]}")
            if history_parts:
                wrapped_hist, hist_rule = guardrails.spotlight_context(history_parts)
                history_block = f"--- PREVIOUS CONVERSATION (untrusted transcript) ---\n{hist_rule}\n{wrapped_hist}\n\n"

        prompt = (
            "You are a knowledgeable assistant that answers questions based on the provided context. "
            "Use the following retrieved document excerpts to answer the user's question. "
            "If the context doesn't contain enough information, say so honestly. "
            "Always cite which source(s) you used.\n"
            f"{security_rule}\n\n"
            f"{history_block}"
            f"{wrapped_context}\n\n"
            f"Question: {question}\n\n"
            "Answer (cite your sources):"
        )

        return prompt
        
    async def compare_documents(
        self,
        doc1_id: str,
        doc2_id: str,
        custom_prompt: str = "",
        *,
        user_id: str | None = None,
        user_role: str = "employee",
        tenant_id: str = "default",
    ) -> str:
        """
        Compare two documents after verifying caller ACL access to both.
        """
        # 1. Verify access & fetch chunks for doc1 and doc2
        meta1 = await vector_service.get_document_metadata(doc1_id)
        if not meta1:
            return f"Error: Could not find document with ID {doc1_id}"
        if not vector_service.is_payload_accessible(meta1, user_id=user_id, user_role=user_role, tenant_id=tenant_id):
            raise PermissionError(f"Access denied for document {doc1_id}")

        meta2 = await vector_service.get_document_metadata(doc2_id)
        if not meta2:
            return f"Error: Could not find document with ID {doc2_id}"
        if not vector_service.is_payload_accessible(meta2, user_id=user_id, user_role=user_role, tenant_id=tenant_id):
            raise PermissionError(f"Access denied for document {doc2_id}")

        chunks1 = await vector_service.get_document_chunks(
            doc1_id, user_id=user_id, user_role=user_role, tenant_id=tenant_id
        )
        if not chunks1:
            return f"Error: Could not find document with ID {doc1_id}"
            
        chunks2 = await vector_service.get_document_chunks(
            doc2_id, user_id=user_id, user_role=user_role, tenant_id=tenant_id
        )
        if not chunks2:
            return f"Error: Could not find document with ID {doc2_id}"
            
        from app.security.guardrails import guardrails
        safe_c1, _ = guardrails.sanitize_context_chunks([{"chunk_text": c, "filename": "doc1"} for c in chunks1])
        safe_c2, _ = guardrails.sanitize_context_chunks([{"chunk_text": c, "filename": "doc2"} for c in chunks2])
        text1 = "\n\n".join(c["chunk_text"] for c in safe_c1)
        text2 = "\n\n".join(c["chunk_text"] for c in safe_c2)
        if not text1 or not text2:
            raise ValueError("One or both documents were blocked by indirect prompt-injection guardrails")

        # Truncate slightly if massive (preventing context length overflow for 8k models)
        MAX_CHARS = 12000
        if len(text1) > MAX_CHARS:
            text1 = text1[:MAX_CHARS] + "... (truncated)"
        if len(text2) > MAX_CHARS:
            text2 = text2[:MAX_CHARS] + "... (truncated)"

        wrapped_docs, security_rule = guardrails.spotlight_context([
            f"[DOCUMENT 1]\n{text1}",
            f"[DOCUMENT 2]\n{text2}",
        ])

        instructions = custom_prompt if custom_prompt.strip() else "Please compare these two documents. Outline the key differences, commonalities, and any contradictions."

        prompt = (
            "You are an expert document analyst. Below are the contents of two distinct documents.\n"
            f"{security_rule}\n"
            f"Instruction: {instructions}\n\n"
            f"{wrapped_docs}\n\n"
            "Analysis:"
        )
        
        logger.info(f"[RAG Compare] Comparing {doc1_id} and {doc2_id}")
        
        result = await ollama_service.generate(
            prompt=prompt,
            temperature=0.3
        )
        
        return result["response"]


# Singleton instance
rag_service = RAGService()
