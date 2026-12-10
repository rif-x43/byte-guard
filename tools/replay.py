import argparse
import asyncio
import json
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx


@dataclass
class DeliveryResult:
    label: str
    expected_status: int
    expected_body: Any
    got_status: int | None
    got_body: Any
    transport_error: str | None = None


def load_night(path: str | Path) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        night = json.load(f)
    if type(night) is not dict:
        raise ValueError("night file must contain a JSON object")
    if type(night.get("deliveries")) is not list:
        raise ValueError("night file must contain a deliveries array")
    return night


def fresh_session_id() -> str:
    return f"T-{uuid.uuid4().hex[:8]}"


def rewrite_event(event: dict[str, Any], session_id: str) -> dict[str, Any]:
    rewritten = dict(event)
    rewritten["session_id"] = session_id
    return rewritten


def delivery_label(delivery: dict[str, Any], index: int) -> str:
    event = delivery.get("event")
    if type(event) is dict and "seq" in event:
        seq = event["seq"]
        if type(seq) is int:
            return f"seq {seq}"
    return f"delivery {index + 1}"


def ooo_file_order(
    night: dict[str, Any],
    group: list[tuple[int, dict[str, Any]]],
    ooo_wave_index: int,
) -> list[tuple[int, dict[str, Any]]]:
    """Use Night 0's wave order when present, otherwise preserve file order."""
    waves = night.get("waves")
    if type(waves) is not list:
        return group

    ooo_waves = [
        wave for wave in waves
        if type(wave) is dict and wave.get("kind") == "ooo"
    ]
    if ooo_wave_index >= len(ooo_waves):
        return group

    order = ooo_waves[ooo_wave_index].get("order")
    if type(order) is not list:
        return group

    rank: dict[int, int] = {}
    for position, seq in enumerate(order):
        if type(seq) is int:
            rank[seq] = position

    if not rank:
        return group

    def delivery_rank(item: tuple[int, dict[str, Any]]) -> tuple[int, int]:
        delivery_index, delivery = item
        event = delivery.get("event")
        seq = event.get("seq") if type(event) is dict else None
        if type(seq) is int and seq in rank:
            return rank[seq], delivery_index
        return len(rank), delivery_index

    return sorted(group, key=delivery_rank)


def diff(result: DeliveryResult) -> list[str]:
    if result.transport_error is not None:
        return [f"{result.label}: {result.transport_error}"]
    if result.expected_status != result.got_status:
        return [
            f"{result.label}: status {result.got_status!r} != "
            f"{result.expected_status!r} ({result.got_body!r})"
        ]

    problems: list[str] = []
    if type(result.expected_body) is not dict:
        if result.got_body != result.expected_body:
            problems.append(
                f"{result.label}: body {result.got_body!r} != "
                f"{result.expected_body!r}"
            )
        elif type(result.got_body) is not type(result.expected_body):
            problems.append(
                f"{result.label}: body type {type(result.got_body).__name__} "
                f"!= {type(result.expected_body).__name__}"
            )
        return problems

    if type(result.got_body) is not dict:
        return [
            f"{result.label}: body {result.got_body!r} is not a JSON object "
            f"(expected keys {sorted(result.expected_body)!r})"
        ]

    for key, expected in result.expected_body.items():
        if key == "explanation":
            continue
        if key not in result.got_body:
            problems.append(f"{result.label}: missing key {key!r}")
            continue
        actual = result.got_body[key]

        if key == "facts":
            if type(expected) is not dict:
                if type(actual) is not type(expected) or actual != expected:
                    problems.append(
                        f"{result.label}: facts {actual!r} != {expected!r}"
                    )
                continue
            if type(actual) is not dict:
                problems.append(
                    f"{result.label}: facts {actual!r} != {expected!r}"
                )
                continue
            for fact_name, fact_expected in expected.items():
                if fact_name not in actual:
                    problems.append(
                        f"{result.label}: missing fact {fact_name!r}"
                    )
                    continue
                fact_actual = actual[fact_name]
                if (
                    type(fact_actual) is not type(fact_expected)
                    or fact_actual != fact_expected
                ):
                    problems.append(
                        f"{result.label}: facts[{fact_name}] "
                        f"{fact_actual!r} != {fact_expected!r}"
                    )
            continue

        if type(actual) is not type(expected) or actual != expected:
            problems.append(
                f"{result.label}: {key} {actual!r} != {expected!r}"
            )

    return problems


def parse_response(response: httpx.Response) -> Any:
    try:
        return response.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        text = response.text
        return text if text else "<empty response body>"


async def send_json(
    client: httpx.AsyncClient,
    event: dict[str, Any],
) -> DeliveryResult:
    try:
        response = await client.post("/decide", json=event)
        return DeliveryResult(
            label="",
            expected_status=0,
            expected_body=None,
            got_status=response.status_code,
            got_body=parse_response(response),
        )
    except httpx.TimeoutException as exc:
        return DeliveryResult(
            label="",
            expected_status=0,
            expected_body=None,
            got_status=None,
            got_body=None,
            transport_error=f"timeout: {exc}",
        )
    except httpx.HTTPError as exc:
        return DeliveryResult(
            label="",
            expected_status=0,
            expected_body=None,
            got_status=None,
            got_body=None,
            transport_error=f"HTTP error: {exc}",
        )
    except Exception as exc:
        return DeliveryResult(
            label="",
            expected_status=0,
            expected_body=None,
            got_status=None,
            got_body=None,
            transport_error=f"unexpected error: {exc}",
        )


async def send_raw(
    client: httpx.AsyncClient,
    raw_body: str,
) -> DeliveryResult:
    try:
        response = await client.post(
            "/decide",
            content=raw_body.encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        return DeliveryResult(
            label="",
            expected_status=0,
            expected_body=None,
            got_status=response.status_code,
            got_body=parse_response(response),
        )
    except httpx.TimeoutException as exc:
        return DeliveryResult(
            label="",
            expected_status=0,
            expected_body=None,
            got_status=None,
            got_body=None,
            transport_error=f"timeout: {exc}",
        )
    except httpx.HTTPError as exc:
        return DeliveryResult(
            label="",
            expected_status=0,
            expected_body=None,
            got_status=None,
            got_body=None,
            transport_error=f"HTTP error: {exc}",
        )
    except Exception as exc:
        return DeliveryResult(
            label="",
            expected_status=0,
            expected_body=None,
            got_status=None,
            got_body=None,
            transport_error=f"unexpected error: {exc}",
        )


def expected_result(delivery: dict[str, Any], label: str,
                    sent: DeliveryResult) -> DeliveryResult:
    return DeliveryResult(
        label=label,
        expected_status=delivery.get("status"),
        expected_body=delivery.get("body"),
        got_status=sent.got_status,
        got_body=sent.got_body,
        transport_error=sent.transport_error,
    )


async def replay_night(
    night: dict[str, Any],
    base_url: str | None,
    session_id: str,
) -> list[DeliveryResult]:
    deliveries = night["deliveries"]
    results: list[DeliveryResult] = []
    ooo_wave_index = 0
    async with httpx.AsyncClient(
        base_url=base_url or "http://in-process",
        timeout=10.0,
        follow_redirects=False,
    ) as client:
        i = 0
        while i < len(deliveries):
            delivery = deliveries[i]
            wave = delivery.get("wave")

            if wave == "pause":
                ms = delivery.get("ms")
                if type(ms) is not int or ms < 0:
                    ms = 0
                await asyncio.sleep(ms / 1000)
                i += 1
                continue

            if wave == "ooo":
                group: list[tuple[int, dict[str, Any]]] = []
                while i < len(deliveries) and deliveries[i].get("wave") == "ooo":
                    group.append((i, deliveries[i]))
                    i += 1
                group = ooo_file_order(night, group, ooo_wave_index)
                ooo_wave_index += 1

                async def send_staggered(
                    position: int,
                    delivery_index: int,
                    d: dict[str, Any],
                ) -> DeliveryResult:
                    await asyncio.sleep(position * 0.050)
                    event = d.get("event")
                    if type(event) is not dict:
                        raise ValueError(
                            f"ooo delivery {delivery_index + 1} event "
                            "must be a JSON object"
                        )
                    sent = await send_json(
                        client,
                        rewrite_event(event, session_id),
                    )
                    return expected_result(
                        d,
                        delivery_label(d, delivery_index),
                        sent,
                    )

                group_results = await asyncio.gather(
                    *(
                        send_staggered(position, delivery_index, d)
                        for position, (delivery_index, d) in enumerate(group)
                    )
                )
                results.extend(group_results)
                continue

            if wave == "rush":
                group: list[tuple[int, dict[str, Any]]] = []
                while i < len(deliveries) and deliveries[i].get("wave") == "rush":
                    group.append((i, deliveries[i]))
                    i += 1

                async def send_rush(
                    delivery_index: int,
                    d: dict[str, Any],
                ) -> DeliveryResult:
                    event = d.get("event")
                    if type(event) is not dict:
                        raise ValueError(
                            f"rush delivery {delivery_index + 1} event "
                            "must be a JSON object"
                        )
                    sent = await send_json(
                        client,
                        rewrite_event(event, session_id),
                    )
                    return expected_result(
                        d,
                        delivery_label(d, delivery_index),
                        sent,
                    )

                group_results = await asyncio.gather(
                    *(
                        send_rush(delivery_index, d)
                        for delivery_index, d in group
                    )
                )
                results.extend(group_results)
                continue

            if wave == "raw":
                label = delivery_label(delivery, i)
                raw_event = delivery.get("event")
                if type(raw_event) is not str:
                    sent = DeliveryResult(
                        label=label,
                        expected_status=delivery.get("status"),
                        expected_body=delivery.get("body"),
                        got_status=None,
                        got_body=None,
                        transport_error=(
                            "raw delivery event must be a raw string body"
                        ),
                    )
                else:
                    sent = await send_raw(client, raw_event)
                    sent = expected_result(delivery, label, sent)
                results.append(sent)
                i += 1
                continue

            event = delivery.get("event")
            if type(event) is not dict:
                raise ValueError(
                    f"{delivery_label(delivery, i)} event must be a JSON object"
                )
            sent = await send_json(
                client,
                rewrite_event(event, session_id),
            )
            results.append(
                expected_result(
                    delivery,
                    delivery_label(delivery, i),
                    sent,
                )
            )
            i += 1
    return results


async def replay_night_copies(
    night: dict[str, Any],
    base_url: str,
    copies: int,
) -> list[tuple[str, list[DeliveryResult]]]:
    return await asyncio.gather(
        *(
            replay_night_one(
                night,
                base_url,
                f"T-{copy_index + 1}-{uuid.uuid4().hex[:8]}",
            )
            for copy_index in range(copies)
        )
    )


async def replay_night_one(
    night: dict[str, Any],
    base_url: str,
    session_id: str,
) -> tuple[str, list[DeliveryResult]]:
    results = await replay_night(night, base_url, session_id)
    return session_id, results


def print_night_report(
    night_name: str,
    copy_reports: list[tuple[str, list[DeliveryResult]]],
) -> bool:
    failed = False
    for session_id, results in copy_reports:
        print(f"\n{night_name} [{session_id}]")
        night_failed = False
        for result in results:
            problems = diff(result)
            if problems:
                night_failed = True
                failed = True
                for problem in problems:
                    print(f"  ❌ {problem}")
            else:
                print(f"  ✅ {result.label}")

        status = "FAIL" if night_failed else "PASS"
        print(
            f"  Summary: {status} "
            f"({len(results)} deliveries checked)"
        )
    return not failed


async def run(
    paths: list[str],
    base_url: str,
    copies: int,
) -> bool:
    all_passed = True

    for path in paths:
        try:
            night = load_night(path)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            print(f"\n{path}")
            print(f"  ❌ load night: {exc}")
            all_passed = False
            continue

        night_name = str(night.get("night") or Path(path).name)
        if copies == 1:
            session_id = fresh_session_id()
            try:
                results = await replay_night(night, base_url, session_id)
                copy_reports = [(session_id, results)]
            except Exception as exc:
                print(f"\n{night_name}")
                print(f"  ❌ replay failed: {exc}")
                all_passed = False
                continue
        else:
            try:
                copy_reports = await replay_night_copies(
                    night,
                    base_url,
                    copies,
                )
            except Exception as exc:
                print(f"\n{night_name}")
                print(f"  ❌ replay failed: {exc}")
                all_passed = False
                continue

        passed = print_night_report(night_name, copy_reports)
        all_passed = all_passed and passed

    return all_passed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Replay Night Watch JSON nights against /decide"
    )
    parser.add_argument(
        "--base-url",
        default="http://127.0.0.1:8000",
        help="base URL of the Night Watch server",
    )
    parser.add_argument(
        "--nights",
        type=int,
        default=1,
        metavar="N",
        help="run N independent copies of every night in parallel",
    )
    parser.add_argument(
        "paths",
        nargs="+",
        help="night JSON files",
    )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.nights < 1:
        parser.error("--nights must be at least 1")

    try:
        passed = asyncio.run(run(args.paths, args.base_url, args.nights))
    except KeyboardInterrupt:
        print("Replay interrupted", file=sys.stderr)
        return 1
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
