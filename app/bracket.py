from __future__ import annotations

from typing import Any


def bracket_size(count: int) -> int:
    """Ближайшая степень двойки, не меньшая count."""
    size = 1
    while size < count:
        size *= 2
    return size


def seed_order(size: int) -> list[int]:
    """Стандартная расстановка сеяных: 1, 8, 4, 5, 2, 7, 3, 6 для size=8."""
    if size < 1 or size & (size - 1):
        raise ValueError("size должен быть степенью двойки")
    order = [1]
    while len(order) < size:
        current = len(order) * 2
        order = [value for seed in order for value in (seed, current + 1 - seed)]
    return order


def build_first_round(image_ids: list[int], size: int) -> list[dict[str, Any]]:
    """Создаёт пары первого раунда.

    Изображения получают сеяные номера 1..N в переданном (перемешанном)
    порядке. Пустые сеяные номера N+1..size становятся bye-соперниками.
    Так как N > size/2, два bye никогда не встречаются друг с другом.
    """
    count = len(image_ids)
    if count < 2:
        raise ValueError("Нужно минимум 2 изображения")
    if size < count or size & (size - 1):
        raise ValueError("Некорректный размер сетки")
    if count <= size // 2:
        raise ValueError("Слишком много bye для корректной сетки")

    by_seed: dict[int, int | None] = {seed: None for seed in range(1, size + 1)}
    for seed, image_id in enumerate(image_ids, start=1):
        by_seed[seed] = image_id

    order = seed_order(size)
    matches: list[dict[str, Any]] = []
    for slot in range(size // 2):
        seed1, seed2 = order[slot * 2], order[slot * 2 + 1]
        image1_id, image2_id = by_seed[seed1], by_seed[seed2]
        if image1_id is None and image2_id is None:
            raise ValueError("В сетке образовалась пустая пара")
        is_bye = image1_id is None or image2_id is None
        matches.append(
            {
                "slot": slot,
                "seed1": seed1,
                "seed2": seed2,
                "image1_id": image1_id,
                "image2_id": image2_id,
                "is_bye": int(is_bye),
                "winner_id": (image1_id or image2_id) if is_bye else None,
            }
        )
    return matches


def round_title(round_no: int, max_round: int) -> str:
    """Название раунда по числу участников, например «1/8 финала»."""
    if max_round <= 0:
        return f"Раунд {round_no}"
    players = 2 ** (max_round - round_no + 1)
    if players == 2:
        return "Финал"
    if players == 4:
        return "Полуфинал"
    if players == 8:
        return "Четвертьфинал"
    return f"1/{players // 2} финала"


def round_label(round_no: int, max_round: int) -> str:
    return f"Раунд {round_no} · {round_title(round_no, max_round)}"
