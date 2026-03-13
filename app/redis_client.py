"""Redis connection and RQ queue setup"""
from redis import Redis
from rq import Queue
from app.config import settings
from typing import Optional

_redis_client: Optional[Redis] = None
_queues: dict = {}


def get_redis_client() -> Redis:
    """Get or create Redis client"""
    global _redis_client
    
    if _redis_client is None:
        if settings.REDIS_URL:
            _redis_client = Redis.from_url(
                settings.REDIS_URL,
                decode_responses=False
            )
        else:
            # Build connection kwargs
            conn_kwargs = {
                "host": settings.REDIS_HOST,
                "port": settings.REDIS_PORT,
                "db": settings.REDIS_DB,
                "decode_responses": False
            }
            # Add password if provided
            if settings.REDIS_PASSWORD:
                conn_kwargs["password"] = settings.REDIS_PASSWORD
            # Add username if provided (Redis 6+ ACL)
            if settings.REDIS_USERNAME:
                conn_kwargs["username"] = settings.REDIS_USERNAME
            
            _redis_client = Redis(**conn_kwargs)
    
    return _redis_client


def get_queue(name: str = None) -> Queue:
    """Get or create RQ queue"""
    global _queues
    
    if name is None:
        name = settings.RQ_QUEUE_NAME
    
    if name not in _queues:
        redis_client = get_redis_client()
        _queues[name] = Queue(name, connection=redis_client)
    
    return _queues[name]


def get_queues() -> dict:
    """Get all configured queues"""
    return {
        "default": get_queue("default"),
        "sentinel_download": get_queue("sentinel_download"),
        "rs_preprocessing": get_queue("rs_preprocessing"),
        "rice_training": get_queue("rice_training"),
        "rice_inference": get_queue("rice_inference"),
    }



