import resource

MOST = 2 << 30


def limit(most: int = MOST) -> None:
    soft, hard = resource.getrlimit(resource.RLIMIT_DATA)
    sizes = [size for size in (soft, hard, most) if size != resource.RLIM_INFINITY]
    resource.setrlimit(resource.RLIMIT_DATA, (min(sizes), hard))
