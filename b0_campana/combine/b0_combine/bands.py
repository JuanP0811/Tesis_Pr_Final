"""Pure service-level ranking bands."""


def make_bands(scores: dict[str, int]) -> list[dict]:
    grouped = {}
    for service, score in scores.items():
        if score > 0:
            grouped.setdefault(score, []).append(service)
    bands = []
    rank = 1
    for score in sorted(grouped, reverse=True):
        services = sorted(grouped[score])
        end = rank + len(services) - 1
        bands.append({"rank_min": rank, "rank_max": end,
                      "score": score, "services": services})
        rank = end + 1
    return bands


def unranked(scores):
    return sorted(service for service, score in scores.items() if score == 0)
