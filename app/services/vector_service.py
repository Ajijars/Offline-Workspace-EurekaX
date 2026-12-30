"""
Vector Service – Qdrant vector database operations.

Handles collection management, document chunk storage,
similarity search, and document deletion.

Supports two modes:
  - Docker mode: connects to Qdrant at QDRANT_HOST:QDRANT_PORT
  - Local mode (fallback): uses file-based storage in ./qdrant_data/
"""

import logging
import uuid
from pathlib import Path
from typing import Optional

from qdrant_client import QdrantClient
from tenacity import retry, stop_after_attempt, wait_exponential
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PointStruct,
    VectorParams,
    SparseVectorParams,
    SparseIndexParams,
    SparseVector,
    Prefetch,
    FusionQuery,
    Fusion,
)

from app.config import get_settings

logger = logging.getLogger(__name__)

# Local fallback storage path
QDRANT_LOCAL_PATH = Path("qdrant_data")


class VectorService:
    """Service class wrapping Qdrant vector database operations."""

    def __init__(self):
        settings = get_settings()
        self.host = settings.QDRANT_HOST
        self.port = settings.QDRANT_PORT
        self.collection_name = settings.QDRANT_COLLECTION_NAME
        self.dimension = settings.EMBEDDING_DIMENSION
        self._client: Optional[QdrantClient] = None
        self._mode: str = "unknown"

    @property
    def client(self) -> QdrantClient:
        """
        Lazy-initialize the Qdrant client.
        
        Tries Docker-based Qdrant first; falls back to local file mode.
        """
        if self._client is None:
            # Try Docker-based Qdrant first
            try:
                client = QdrantClient(host=self.host, port=self.port, timeout=5)
                client.get_collections()  # Test connectivity
                self._client = client
                self._mode = "docker"
                logger.info(f"Qdrant connected (Docker) at {self.host}:{self.port}")
            except Exception:
                # Fall back to local file storage
                QDRANT_LOCAL_PATH.mkdir(parents=True, exist_ok=True)
                self._client = QdrantClient(path=str(QDRANT_LOCAL_PATH))
                self._mode = "local"
                logger.info(f"Qdrant running (local mode) at {QDRANT_LOCAL_PATH.absolute()}")
        return self._client

    @property
    def mode(self) -> str:
        """Return the current Qdrant connection mode."""
        _ = self.client  # Ensure initialized
        return self._mode

    def supports_sparse(self) -> bool:
        """Check if the target collection is configured with the 'sparse' vector."""
        try:
            info = self.client.get_collection(self.collection_name)
            sparse_config = getattr(getattr(info, "config", None), "params", None)
            sparse_dict = getattr(sparse_config, "sparse_vectors", None)
            return bool(sparse_dict and "sparse" in sparse_dict)
        except Exception:
            return False

    # ──────────────────────────────────────────────
    # Collection Management
    # ──────────────────────────────────────────────

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=5))
    async def init_collection(self) -> bool:
        """
        Create the vector collection if it doesn't exist.
        
        Uses cosine similarity and the configured embedding dimension.
        """
        try:
            collections = self.client.get_collections().collections
            existing = [c.name for c in collections]

            if self.collection_name not in existing:
                self.client.create_collection(
                    collection_name=self.collection_name,
                    vectors_config=VectorParams(
                        size=self.dimension,
                        distance=Distance.COSINE
                    ),
                    sparse_vectors_config={
                        "sparse": SparseVectorParams(
                            index=SparseIndexParams(on_disk=False)
                        )
                    }
                )
                logger.info(f"Created Qdrant collection: {self.collection_name}")
            else:
                # Ensure sparse config is enabled for existing collections
                if not self.supports_sparse():
                    try:
                        info = self.client.get_collection(self.collection_name)
                        points_count = getattr(info, "points_count", 0) or 0
                        if points_count == 0:
                            logger.info(f"Recreating empty collection '{self.collection_name}' with sparse vector support")
                            self.client.delete_collection(self.collection_name)
                            self.client.create_collection(
                                collection_name=self.collection_name,
                                vectors_config=VectorParams(
                                    size=self.dimension,
                                    distance=Distance.COSINE
                                ),
                                sparse_vectors_config={
                                    "sparse": SparseVectorParams(
                                        index=SparseIndexParams(on_disk=False)
                                    )
                                }
                            )
                        else:
                            self.client.update_collection(
                                collection_name=self.collection_name,
                                sparse_vectors_config={
                                    "sparse": SparseVectorParams(
                                        index=SparseIndexParams(on_disk=False)
                                    )
                                }
                            )
                    except Exception as e:
                        logger.warning(f"Could not update/recreate collection for sparse: {e}")
                logger.info(f"Qdrant collection exists: {self.collection_name}")

            return True
        except Exception as e:
            logger.error(f"Failed to initialize Qdrant collection: {e}")
            return False

    async def check_health(self) -> bool:
        """Check if Qdrant is reachable."""
        try:
            self.client.get_collections()
            return True
        except Exception as e:
            logger.warning(f"Qdrant health check failed: {e}")
            return False

    async def get_collection_stats(self) -> dict:
        """Return collection statistics (vector count, etc.)."""
        try:
            info = self.client.get_collection(self.collection_name)
            points = info.points_count or 0
            # qdrant-client >= 1.10 reports vectors_count as None for unnamed/multi-vector collections
            vectors = info.vectors_count if info.vectors_count is not None else points
            return {
                "vectors_count": vectors,
                "points_count": points,
                "status": str(info.status),
            }
        except Exception:
            return {"vectors_count": 0, "points_count": 0, "status": "error"}

    # ──────────────────────────────────────────────
    # Access Control (Fail-Closed User / Role / Tenant)
    # ──────────────────────────────────────────────

    @staticmethod
    def is_payload_accessible(
        payload: Optional[dict],
        *,
        user_id: Optional[str] = None,
        user_role: str = "employee",
        tenant_id: str = "default",
    ) -> bool:
        """Defense-in-depth ACL check matching Qdrant Filter semantics."""
        if user_role == "admin":
            return True
        if not user_id:
            return False
        if not payload:
            return False
        doc_tenant = payload.get("tenant_id")
        if doc_tenant != tenant_id:
            return False
        if payload.get("owner_id") == user_id:
            return True
        if payload.get("visibility") == "shared":
            return True
        allowed_roles = payload.get("allowed_roles")
        if isinstance(allowed_roles, list) and user_role in allowed_roles:
            return True
        return False

    @staticmethod
    def build_acl_filter(
        *,
        user_id: Optional[str] = None,
        user_role: str = "employee",
        doc_id: Optional[str] = None,
        tenant_id: str = "default",
    ) -> tuple[bool, Optional[Filter]]:
        """
        Build a Qdrant Filter enforcing user/role/tenant isolation at query time.

        Returns:
            (allowed_to_query, qdrant_filter)
            If allowed_to_query is False, caller MUST fail closed and return empty results.
        """
        must_conditions: list = []
        if doc_id:
            must_conditions.append(
                FieldCondition(key="doc_id", match=MatchValue(value=doc_id))
            )

        if user_role == "admin":
            return True, (Filter(must=must_conditions) if must_conditions else None)

        # Non-admin callers without a verified user_id fail closed
        if not user_id:
            return False, None

        acl_should = [
            FieldCondition(key="owner_id", match=MatchValue(value=user_id)),
            FieldCondition(key="visibility", match=MatchValue(value="shared")),
            FieldCondition(key="allowed_roles", match=MatchValue(value=user_role)),
        ]
        must_conditions.append(Filter(should=acl_should))
        # Restrict non-admins to matching tenant_id (legacy points without owner_id won't pass acl_should anyway)
        must_conditions.append(
            FieldCondition(key="tenant_id", match=MatchValue(value=tenant_id))
        )
        return True, Filter(must=must_conditions)

    # ──────────────────────────────────────────────
    # CRUD Operations
    # ──────────────────────────────────────────────

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=5))
    async def upsert_chunks(
        self,
        doc_id: str,
        chunks: list[str],
        vectors: list[list[float]],
        sparse_vectors: Optional[list[dict]] = None,
        metadata: Optional[dict] = None,
        *,
        owner_id: str = "",
        visibility: str = "private",
        allowed_roles: Optional[list[str]] = None,
        tenant_id: str = "default",
    ) -> int:
        """
        Store document chunks with embeddings and ACL metadata in Qdrant.

        Legacy chunks without owner_id remain inaccessible to non-admin users (fail-closed)
        while staying preserved for admin review/backfill.
        """
        if len(chunks) != len(vectors):
            raise ValueError("chunks and vectors must have the same length")

        if metadata is None:
            metadata = {}

        if visibility not in ("private", "shared", "role"):
            visibility = "private"
        roles = list(allowed_roles) if allowed_roles is not None else (
            ["admin", "employee"] if visibility == "shared" else ["admin"]
        )

        can_use_sparse = self.supports_sparse()

        points = []
        for i, chunk in enumerate(chunks):
            vector = vectors[i]
            sparse = sparse_vectors[i] if (can_use_sparse and sparse_vectors and i < len(sparse_vectors)) else None
            point_id = str(uuid.uuid4())
            vector_dict = {"": vector}
            if sparse and isinstance(sparse, dict) and sparse.get("indices") and len(sparse["indices"]) > 0:
                vector_dict["sparse"] = SparseVector(
                    indices=sparse["indices"],
                    values=sparse["values"]
                )
            points.append(
                PointStruct(
                    id=point_id,
                    vector=vector_dict,
                    payload={
                        "doc_id": doc_id,
                        "chunk_index": i,
                        "chunk_text": chunk,
                        "filename": metadata.get("filename", ""),
                        "file_type": metadata.get("file_type", ""),
                        "file_path": metadata.get("file_path", ""),
                        "total_chunks": len(chunks),
                        "content_sha256": metadata.get("content_sha256") or metadata.get("sha256", ""),
                        "owner_id": owner_id,
                        "visibility": visibility,
                        "allowed_roles": roles,
                        "tenant_id": tenant_id,
                    }
                )
            )

        # Upsert in batches of 100 with resilient dense fallback
        batch_size = 100
        try:
            for start in range(0, len(points), batch_size):
                batch = points[start:start + batch_size]
                self.client.upsert(
                    collection_name=self.collection_name,
                    points=batch
                )
        except Exception as e:
            if "Not existing vector name error" in str(e) or "sparse" in str(e).lower():
                logger.warning(f"Upsert with sparse failed ({e}), retrying dense-only...")
                for idx_p, p in enumerate(points):
                    if isinstance(p.vector, dict) and "sparse" in p.vector:
                        p.vector = {"": vectors[idx_p]}
                for start in range(0, len(points), batch_size):
                    batch = points[start:start + batch_size]
                    self.client.upsert(
                        collection_name=self.collection_name,
                        points=batch
                    )
            else:
                raise

        logger.info(
            f"Stored {len(points)} chunks for doc '{doc_id}' "
            f"({metadata.get('filename', 'unknown')})"
        )
        return len(points)

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=5))
    async def search(
        self,
        query_vector: list[float],
        sparse_query_vector: Optional[dict] = None,
        top_k: int = 5,
        doc_id: Optional[str] = None,
        *,
        user_id: Optional[str] = None,
        user_role: str = "employee",
        tenant_id: str = "default",
    ) -> list[dict]:
        """
        Perform ACL-filtered similarity search in the vector store.

        Fails closed (returns []) if a non-admin caller has no user_id.
        """
        allowed, search_filter = self.build_acl_filter(
            user_id=user_id,
            user_role=user_role,
            doc_id=doc_id,
            tenant_id=tenant_id,
        )
        if not allowed:
            logger.warning("[VectorService] Refusing unfiltered search for non-admin without user_id")
            return []

        can_use_sparse = self.supports_sparse()
        has_sparse = (
            can_use_sparse
            and sparse_query_vector 
            and isinstance(sparse_query_vector, dict) 
            and sparse_query_vector.get("indices") 
            and len(sparse_query_vector["indices"]) > 0
        )
        try:
            if has_sparse:
                results = self.client.query_points(
                    collection_name=self.collection_name,
                    prefetch=[
                        Prefetch(
                            query=query_vector,
                            using="",
                            limit=top_k * 2,
                            filter=search_filter,
                        ),
                        Prefetch(
                            query=SparseVector(
                                indices=sparse_query_vector["indices"],
                                values=sparse_query_vector["values"]
                            ),
                            using="sparse",
                            limit=top_k * 2,
                            filter=search_filter,
                        ),
                    ],
                    query=FusionQuery(fusion=Fusion.RRF),
                    limit=top_k,
                    with_payload=True,
                ).points
            else:
                results = self.client.search(
                    collection_name=self.collection_name,
                    query_vector=query_vector,
                    limit=top_k,
                    query_filter=search_filter,
                    with_payload=True,
                )
        except Exception as e:
            logger.warning(f"Hybrid search failed, falling back to dense search: {e}")
            results = self.client.search(
                collection_name=self.collection_name,
                query_vector=query_vector,
                limit=top_k,
                query_filter=search_filter,
                with_payload=True,
            )

        return [
            {
                "chunk_text": hit.payload.get("chunk_text", ""),
                "score": round(hit.score, 4) if hit.score is not None else 0.0,
                "filename": hit.payload.get("filename", ""),
                "chunk_index": hit.payload.get("chunk_index", 0),
                "doc_id": hit.payload.get("doc_id", ""),
                "owner_id": hit.payload.get("owner_id", ""),
                "visibility": hit.payload.get("visibility", "private"),
            }
            for hit in results
            if self.is_payload_accessible(
                hit.payload, user_id=user_id, user_role=user_role, tenant_id=tenant_id
            )
        ]

    async def delete_document(self, doc_id: str) -> bool:
        """Delete all chunks belonging to a specific document."""
        try:
            self.client.delete(
                collection_name=self.collection_name,
                points_selector=Filter(
                    must=[
                        FieldCondition(
                            key="doc_id",
                            match=MatchValue(value=doc_id)
                        )
                    ]
                ),
            )
            logger.info(f"Deleted all chunks for doc_id: {doc_id}")
            return True
        except Exception as e:
            logger.error(f"Failed to delete document {doc_id}: {e}")
            return False

    async def find_document_by_sha256(
        self,
        sha256: str,
        *,
        owner_id: str,
        tenant_id: str = "default",
    ) -> Optional[dict]:
        """
        Look up an already-indexed document matching content_sha256 scoped strictly
        to the SAME owner_id and tenant_id (never leaks cross-user or cross-tenant hashes).
        """
        if not sha256 or not owner_id:
            return None
        try:
            records, _ = self.client.scroll(
                collection_name=self.collection_name,
                scroll_filter=Filter(
                    must=[
                        FieldCondition(key="content_sha256", match=MatchValue(value=sha256)),
                        FieldCondition(key="owner_id", match=MatchValue(value=owner_id)),
                        FieldCondition(key="tenant_id", match=MatchValue(value=tenant_id)),
                    ]
                ),
                limit=1,
                with_payload=True,
                with_vectors=False,
            )
            if not records or not records[0].payload:
                return None
            p = records[0].payload
            if (
                p.get("content_sha256") != sha256
                or p.get("owner_id") != owner_id
                or p.get("tenant_id") != tenant_id
            ):
                return None
            return {
                "doc_id": p.get("doc_id", ""),
                "filename": p.get("filename", ""),
                "file_type": p.get("file_type", ""),
                "file_path": p.get("file_path", ""),
                "total_chunks": p.get("total_chunks", 0),
                "content_sha256": p.get("content_sha256", ""),
                "owner_id": p.get("owner_id", ""),
                "tenant_id": p.get("tenant_id", tenant_id),
            }
        except Exception as e:
            logger.warning(f"Failed SHA-256 dedup lookup: {e}")
            return None

    async def get_document_metadata(self, doc_id: str) -> Optional[dict]:
        """Fetch metadata & ACL fields for a single document (first chunk)."""
        try:
            records, _ = self.client.scroll(
                collection_name=self.collection_name,
                scroll_filter=Filter(
                    must=[FieldCondition(key="doc_id", match=MatchValue(value=doc_id))]
                ),
                limit=1,
                with_payload=True,
                with_vectors=False,
            )
            if not records or not records[0].payload:
                return None
            p = records[0].payload
            return {
                "doc_id": p.get("doc_id", doc_id),
                "filename": p.get("filename", ""),
                "file_type": p.get("file_type", ""),
                "file_path": p.get("file_path", ""),
                "owner_id": p.get("owner_id", ""),
                "visibility": p.get("visibility", "private"),
                "allowed_roles": p.get("allowed_roles", []),
                "tenant_id": p.get("tenant_id", "default"),
            }
        except Exception as e:
            logger.error(f"Failed to fetch metadata for {doc_id}: {e}")
            return None

    async def update_document_acl(
        self,
        doc_id: str,
        *,
        visibility: str,
        allowed_roles: Optional[list[str]] = None,
    ) -> int:
        """Update ACL payload fields on all chunks belonging to doc_id without re-embedding."""
        if visibility not in ("private", "shared", "role"):
            raise ValueError("visibility must be 'private', 'shared', or 'role'")
        roles = list(allowed_roles) if allowed_roles is not None else (
            ["admin", "employee"] if visibility == "shared" else ["admin"]
        )
        point_ids: list = []
        offset = None
        while True:
            records, next_offset = self.client.scroll(
                collection_name=self.collection_name,
                scroll_filter=Filter(
                    must=[FieldCondition(key="doc_id", match=MatchValue(value=doc_id))]
                ),
                limit=100,
                offset=offset,
                with_payload=False,
                with_vectors=False,
            )
            point_ids.extend([r.id for r in records])
            if next_offset is None:
                break
            offset = next_offset
        if point_ids:
            for start in range(0, len(point_ids), 100):
                self.client.set_payload(
                    collection_name=self.collection_name,
                    payload={"visibility": visibility, "allowed_roles": roles},
                    points=point_ids[start:start + 100],
                )
        return len(point_ids)

    async def backfill_legacy_acl(
        self,
        *,
        owner_id: str,
        visibility: str = "private",
        allowed_roles: Optional[list[str]] = None,
        tenant_id: str = "default",
    ) -> int:
        """Tag legacy Qdrant points missing owner_id without deleting or re-embedding vectors."""
        if visibility not in ("private", "shared", "role"):
            raise ValueError("visibility must be 'private', 'shared', or 'role'")
        roles = list(allowed_roles) if allowed_roles is not None else (
            ["admin", "employee"] if visibility == "shared" else ["admin"]
        )
        updated = 0
        offset = None
        while True:
            records, next_offset = self.client.scroll(
                collection_name=self.collection_name,
                limit=100,
                offset=offset,
                with_payload=True,
                with_vectors=False,
            )
            legacy_ids = [
                r.id for r in records
                if not r.payload or not r.payload.get("owner_id")
            ]
            if legacy_ids:
                self.client.set_payload(
                    collection_name=self.collection_name,
                    payload={
                        "owner_id": owner_id,
                        "visibility": visibility,
                        "allowed_roles": roles,
                        "tenant_id": tenant_id,
                    },
                    points=legacy_ids,
                )
                updated += len(legacy_ids)
            if next_offset is None:
                break
            offset = next_offset
        logger.info(f"[VectorService] Backfilled ACL metadata on {updated} legacy chunk(s)")
        return updated

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=5))
    async def get_document_chunks(
        self,
        doc_id: str,
        *,
        user_id: Optional[str] = None,
        user_role: str = "employee",
        tenant_id: str = "default",
    ) -> list[str]:
        """
        Retrieve all ordered text chunks for a specific document (ACL-enforced).
        """
        allowed, scroll_filter = self.build_acl_filter(
            user_id=user_id,
            user_role=user_role,
            doc_id=doc_id,
            tenant_id=tenant_id,
        )
        if not allowed:
            return []

        try:
            indexed_chunks: list[tuple[int, str]] = []
            offset = None

            while True:
                response = self.client.scroll(
                    collection_name=self.collection_name,
                    scroll_filter=scroll_filter,
                    limit=100,
                    offset=offset,
                    with_payload=True,
                    with_vectors=False,
                )

                records, next_page_offset = response

                for record in records:
                    if (
                        record.payload
                        and "chunk_text" in record.payload
                        and self.is_payload_accessible(
                            record.payload, user_id=user_id, user_role=user_role, tenant_id=tenant_id
                        )
                    ):
                        idx = record.payload.get("chunk_index", 0)
                        indexed_chunks.append((int(idx), record.payload["chunk_text"]))

                if next_page_offset is None:
                    break
                offset = next_page_offset

            indexed_chunks.sort(key=lambda item: item[0])
            chunks = [text for _, text in indexed_chunks]
            logger.info(f"Retrieved {len(chunks)} ordered chunks for document {doc_id}")
            return chunks
            
        except Exception as e:
            logger.error(f"Error retrieving chunks for {doc_id} from Qdrant: {e}")
            return []

    async def list_documents(
        self,
        *,
        user_id: Optional[str] = None,
        user_role: str = "employee",
        tenant_id: str = "default",
    ) -> list[dict]:
        """
        List unique documents accessible to the caller (fail-closed for non-admins without user_id).
        """
        allowed, scroll_filter = self.build_acl_filter(
            user_id=user_id,
            user_role=user_role,
            tenant_id=tenant_id,
        )
        if not allowed:
            return []

        try:
            documents = {}
            offset = None
            batch_size = 100

            while True:
                result = self.client.scroll(
                    collection_name=self.collection_name,
                    scroll_filter=scroll_filter,
                    limit=batch_size,
                    offset=offset,
                    with_payload=True,
                    with_vectors=False,
                )

                points, next_offset = result

                for point in points:
                    if not self.is_payload_accessible(
                        point.payload, user_id=user_id, user_role=user_role, tenant_id=tenant_id
                    ):
                        continue
                    doc_id = point.payload.get("doc_id", "")
                    if doc_id not in documents:
                        documents[doc_id] = {
                            "doc_id": doc_id,
                            "filename": point.payload.get("filename", ""),
                            "file_type": point.payload.get("file_type", ""),
                            "file_path": point.payload.get("file_path", ""),
                            "owner_id": point.payload.get("owner_id", ""),
                            "visibility": point.payload.get("visibility", "private"),
                            "allowed_roles": point.payload.get("allowed_roles", []),
                            "chunk_count": 0,
                        }
                    documents[doc_id]["chunk_count"] += 1

                if next_offset is None:
                    break
                offset = next_offset

            return list(documents.values())

        except Exception as e:
            logger.error(f"Failed to list documents: {e}")
            return []

    async def get_collection_info(self) -> dict:
        """Get collection statistics."""
        try:
            info = self.client.get_collection(self.collection_name)
            points = info.points_count or 0
            vectors = info.vectors_count if info.vectors_count is not None else points
            return {
                "name": self.collection_name,
                "points_count": points,
                "vectors_count": vectors,
                "status": info.status.value if info.status else "unknown",
                "mode": self._mode,
            }
        except Exception as e:
            logger.error(f"Failed to get collection info: {e}")
            return {
                "name": self.collection_name,
                "points_count": 0,
                "status": "error",
                "error": str(e),
                "mode": self._mode,
            }


# Singleton instance
vector_service = VectorService()
