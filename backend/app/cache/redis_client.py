"""Redis cache & pub/sub abstraction with seamless in-memory fallback."""
from __future__ import annotations

import json
from typing import Any

from app.config import get_settings
from app.logging_config import get_logger

logger = get_logger(__name__)


class CacheService:
    def __init__(self) -> None:
        self._memory: dict[str, Any] = {}
        self._redis = None
        settings = get_settings()
        if settings.redis_url:
            try:
                import redis

                client = redis.Redis.from_url(settings.redis_url, decode_responses=True, socket_connect_timeout=1.5)
                client.ping()
                self._redis = client
                logger.info("Connected to Redis cache", extra={"context": {"url": settings.redis_url}})
            except Exception as exc:
                logger.warning("Redis unavailable, using in-memory cache fallback", extra={"context": {"err": str(exc)}})

    @property
    def backend_name(self) -> str:
        return "redis" if self._redis is not None else "in_memory"

    def get_json(self, key: str) -> Any | None:
        if self._redis is not None:
            raw = self._redis.get(key)
            return json.loads(raw) if raw is not None else None
        return self._memory.get(key)

    def set_json(self, key: str, value: Any, ttl_seconds: int = 3600) -> None:
        if self._redis is not None:
            self._redis.setex(key, ttl_seconds, json.dumps(value, default=str))
        else:
            self._memory[key] = value

    def delete(self, key: str) -> None:
        if self._redis is not None:
            self._redis.delete(key)
        else:
            self._memory.pop(key, None)

    def publish(self, channel: str, payload: dict[str, Any]) -> None:
        if self._redis is not None:
            try:
                self._redis.publish(channel, json.dumps(payload, default=str))
            except Exception:
                pass


cache_service = CacheService()
