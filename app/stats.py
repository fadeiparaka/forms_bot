from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from .repositories import Repository

STATUS_LABELS = {
    "draft": "черновик",
    "active": "приём ответов",
    "paused": "пауза",
    "finished": "завершён",
}


def fmt_percent(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:.0f}%"


def _placement_counts(
    matches: list[dict[str, Any]], rounds: int
) -> tuple[Counter[int], Counter[int], Counter[int]]:
    """Считает места по личным сеткам: 1 место, 2 место, 3–4 место."""
    first: Counter[int] = Counter()
    second: Counter[int] = Counter()
    third: Counter[int] = Counter()
    if rounds < 1:
        return first, second, third
    by_user: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for match in matches:
        if match["user_id"] is None or match["is_tiebreak"]:
            continue
        by_user[int(match["user_id"])].append(match)
    for user_matches in by_user.values():
        final = next(
            (
                m
                for m in user_matches
                if int(m["round"]) == rounds and m["winner_id"] is not None
            ),
            None,
        )
        if final is None:
            continue
        winner_id = final["winner_id"]
        runner_id = (
            final["image2_id"]
            if winner_id == final["image1_id"]
            else final["image1_id"]
        )
        if winner_id is not None:
            first[int(winner_id)] += 1
        if runner_id is not None:
            second[int(runner_id)] += 1
        if rounds >= 2:
            for match in user_matches:
                if (
                    int(match["round"]) == rounds - 1
                    and not match["is_bye"]
                    and match["winner_id"] is not None
                ):
                    loser_id = (
                        match["image2_id"]
                        if match["winner_id"] == match["image1_id"]
                        else match["image1_id"]
                    )
                    if loser_id is not None:
                        third[int(loser_id)] += 1
    return first, second, third


async def build_stats(repo: Repository, tournament_id: int) -> dict[str, Any] | None:
    tournament = await repo.tournaments.get(tournament_id)
    if tournament is None:
        return None

    images = await repo.images.all(tournament_id)
    votes = await repo.votes.all_image_votes(tournament_id)
    matches = await repo.matches.all(tournament_id)
    rounds = int(tournament["rounds"] or 0)

    wins: Counter[int] = Counter()
    shown: Counter[int] = Counter()
    for vote in votes:
        shown[vote["image1_id"]] += 1
        shown[vote["image2_id"]] += 1
        wins[vote["chosen_image_id"]] += 1

    first, second, third = _placement_counts(matches, rounds)

    items: list[dict[str, Any]] = []
    for image in images:
        image_id = int(image["id"])
        total = shown[image_id]
        won = wins[image_id]
        percent = (won * 100.0 / total) if total else None
        items.append(
            {
                "id": image_id,
                "title": image["title"],
                "file_id": image["file_id"],
                "local_path": image["local_path"],
                "is_document": image.get("is_document", 0),
                "first": first[image_id],
                "second": second[image_id],
                "third": third[image_id],
                "wins": won,
                "losses": total - won,
                "total": total,
                "percent": percent,
            }
        )

    ranking = sorted(
        items,
        key=lambda item: (
            -item["first"],
            -item["second"],
            -item["third"],
            -item["wins"],
            -(item["percent"] if item["percent"] is not None else -1.0),
            item["id"],
        ),
    )
    for index, item in enumerate(ranking, start=1):
        item["order"] = index

    top10 = [item for item in ranking if item["total"] > 0][:10]

    summary = {
        "status": tournament["status"],
        "status_label": STATUS_LABELS.get(tournament["status"], tournament["status"]),
        "images": len(images),
        "participants": await repo.users.count_participants(),
        "started": await repo.participations.count_started(tournament_id),
        "completed": await repo.participations.count_completed(tournament_id),
        "voters": await repo.votes.voters_count(tournament_id),
        "votes": len(votes),
        "matches_planned": max(len(images) - 1, 0),
        "rounds": rounds,
    }

    return {
        "tournament": tournament,
        "images": items,
        "ranking": ranking,
        "top10": top10,
        "summary": summary,
    }
