#!/usr/bin/env python3
"""
RQ Worker script for processing jobs from Redis queues.

Usage:
    python worker.py --queue <queue_name>

Example:
    python worker.py --queue sentinel_download
    python worker.py --queue rs_preprocessing
    python worker.py --queue rice_training
    python worker.py --queue rice_inference
    python worker.py --queue default
"""

import os
import sys
import argparse
import socket
from pathlib import Path

# Add app directory to path
app_dir = Path(__file__).parent / "app"
if app_dir.exists():
    sys.path.insert(0, str(app_dir))

from app.redis_client import get_redis_client, get_queue
from rq import Worker


def _build_worker_name(queue_name: str) -> str:
    """Build a unique worker name for scaled replicas."""
    explicit = os.getenv("RQ_WORKER_NAME", "").strip()
    if explicit:
        return explicit
    host = socket.gethostname()
    pid = os.getpid()
    return f"worker-{queue_name}-{host}-{pid}"


def main():
    parser = argparse.ArgumentParser(description="RQ Worker for processing jobs from Redis queues")
    parser.add_argument(
        "--queue",
        type=str,
        default="default",
        help="Queue name to process jobs from (default: default)",
        choices=["default", "sentinel_download", "rs_preprocessing", "rice_training", "rice_inference"]
    )
    parser.add_argument(
        "--burst",
        action="store_true",
        help="Run in burst mode (exit after processing all jobs)"
    )
    
    args = parser.parse_args()
    
    # Get Redis connection
    redis_conn = get_redis_client()
    
    # Get queue
    queue = get_queue(args.queue)
    
    # Create worker
    worker = Worker([queue], connection=redis_conn, name=_build_worker_name(args.queue))
    
    print(f"Starting RQ worker for queue: {args.queue}")
    print(f"Worker name: {worker.name}")
    print(f"Redis: {redis_conn.connection_pool.connection_kwargs.get('host', 'localhost')}:{redis_conn.connection_pool.connection_kwargs.get('port', 6379)}")
    
    # Run worker
    try:
        if args.burst:
            worker.work(burst=True)
        else:
            worker.work()
    except KeyboardInterrupt:
        print("\nWorker stopped by user")
        sys.exit(0)
    except Exception as e:
        print(f"Worker error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
