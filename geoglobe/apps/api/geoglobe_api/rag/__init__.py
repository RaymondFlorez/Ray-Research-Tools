"""RAG subsystem: geo-tagged retrieval (ARCHITECTURE §6.2, §7)."""

from .service import RagService, RagUnavailable, build_rag_service, build_seeded_service
from .store import RagHit

__all__ = [
    "RagService",
    "RagUnavailable",
    "build_rag_service",
    "build_seeded_service",
    "RagHit",
]
