from redis import Redis
from redis.backoff import NoBackoff
from redis.retry import Retry


def short_timeout_redis(url: str) -> Redis:
    return Redis.from_url(
        url, decode_responses=True, socket_timeout=0.25, socket_connect_timeout=0.25,
        retry=Retry(NoBackoff(), 0),
    )
