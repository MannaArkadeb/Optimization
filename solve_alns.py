from __future__ import annotations

import argparse
import copy
import dataclasses
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
from alns import ALNS
from alns.accept import SimulatedAnnealing
from alns.select import RouletteWheel
from alns.stop import MaxRuntime

from solve_ortools import haversine_km, parse_workbook


SHARING_LIMITS = {"single": 1, "double": 2, "triple": 3, "any": 999}
UNASSIGNED_PENALTY = 50_000.0
INFEASIBLE_ROUTE_PENALTY = 1_000_000.0
PREFERENCE_PENALTY = 150.0


@dataclasses.dataclass
class ALNSState:
    routes: list[list[str]]
    unassigned: list[str]
    data: Any

    def copy(self) -> "ALNSState":
        return ALNSState(copy.deepcopy(self.routes), self.unassigned.copy(), self.data)

    def objective(self) -> float:
        evaluation = evaluate_state(self)
        return evaluation["objective"]

    @property
    def cost(self) -> float:
        return self.objective()


def sharing_limit(employee) -> int:
    return SHARING_LIMITS.get(str(employee.sharing_preference).strip().lower(), 999)


def evaluate_route(route: list[str], vehicle, data) -> dict[str, Any]:
    employees = data.employees_by_id
    office_lat = data.office_lat
    office_lng = data.office_lng

    current_time = vehicle.available_from
    current_lat = vehicle.current_lat
    current_lng = vehicle.current_lng
    route_cost = 0.0
    employee_times: dict[str, dict[str, float]] = {}
    feasible = True
    route_penalty = 0.0

    if len(route) > vehicle.capacity:
        feasible = False

    for employee_id in route:
        employee = employees[employee_id]
        distance_km = haversine_km(current_lat, current_lng, employee.pickup_lat, employee.pickup_lng)
        travel_minutes = (distance_km / vehicle.avg_speed_kmph) * 60.0
        current_time += travel_minutes
        if current_time < employee.earliest_pickup:
            current_time = employee.earliest_pickup
        if current_time > employee.latest_drop:
            feasible = False
        employee_times[employee_id] = {"pickup": current_time}
        route_cost += distance_km * vehicle.cost_per_km
        current_lat = employee.pickup_lat
        current_lng = employee.pickup_lng

        if employee.vehicle_preference == "premium" and vehicle.category != "premium":
            route_penalty += PREFERENCE_PENALTY

    route_size = len(route)
    for employee_id in route:
        employee = employees[employee_id]
        route_penalty += max(0, route_size - sharing_limit(employee)) * (PREFERENCE_PENALTY / 2)

    distance_km = haversine_km(current_lat, current_lng, office_lat, office_lng)
    current_time += (distance_km / vehicle.avg_speed_kmph) * 60.0
    route_cost += distance_km * vehicle.cost_per_km
    office_time = current_time

    for employee_id in route:
        employee = employees[employee_id]
        if office_time > employee.latest_drop:
            feasible = False
        employee_times[employee_id]["delivery"] = office_time

    route_time = max(0.0, office_time - vehicle.available_from)
    employee_time = sum(max(0.0, office_time - times["pickup"]) for times in employee_times.values())

    return {
        "feasible": feasible,
        "route_cost": route_cost,
        "route_time": route_time,
        "employee_time": employee_time,
        "penalty": route_penalty,
        "office_time": office_time,
        "employee_times": employee_times,
    }


def evaluate_state(state: ALNSState) -> dict[str, Any]:
    total_cost = 0.0
    total_employee_time = 0.0
    penalty = len(state.unassigned) * UNASSIGNED_PENALTY
    route_details: list[dict[str, Any]] = []

    for vehicle, route in zip(state.data.vehicles, state.routes, strict=False):
        metrics = evaluate_route(route, vehicle, state.data)
        total_cost += metrics["route_cost"]
        total_employee_time += metrics["employee_time"]
        penalty += metrics["penalty"]
        if not metrics["feasible"]:
            penalty += INFEASIBLE_ROUTE_PENALTY
        route_details.append(metrics)

    objective = (
        float(state.data.metadata.get("objective_cost_weight", 0.7)) * total_cost
        + float(state.data.metadata.get("objective_time_weight", 0.3)) * total_employee_time
        + penalty
    )

    return {
        "objective": objective,
        "total_cost": total_cost,
        "total_employee_time": total_employee_time,
        "penalty": penalty,
        "route_details": route_details,
    }


def best_insertion(state: ALNSState, employee_id: str) -> tuple[int | None, int | None, float | None]:
    best_vehicle = None
    best_position = None
    best_objective = None

    for vehicle_idx, route in enumerate(state.routes):
        for position in range(len(route) + 1):
            candidate = state.copy()
            candidate.routes[vehicle_idx].insert(position, employee_id)
            if employee_id in candidate.unassigned:
                candidate.unassigned.remove(employee_id)
            route_metrics = evaluate_route(candidate.routes[vehicle_idx], candidate.data.vehicles[vehicle_idx], candidate.data)
            if not route_metrics["feasible"]:
                continue
            objective = candidate.objective()
            if best_objective is None or objective < best_objective:
                best_vehicle = vehicle_idx
                best_position = position
                best_objective = objective

    return best_vehicle, best_position, best_objective


def build_initial_state(data) -> ALNSState:
    state = ALNSState(routes=[[] for _ in data.vehicles], unassigned=[], data=data)
    ordered_employees = sorted(
        data.employees,
        key=lambda employee: (
            sharing_limit(employee),
            int(employee.priority),
            employee.earliest_pickup,
            employee.latest_drop,
            employee.employee_id,
        ),
    )

    for employee in ordered_employees:
        vehicle_idx, position, _ = best_insertion(state, employee.employee_id)
        if vehicle_idx is None:
            state.unassigned.append(employee.employee_id)
            continue
        state.routes[vehicle_idx].insert(position, employee.employee_id)

    return state


def remove_empty_routes(state: ALNSState) -> ALNSState:
    state.routes = [route for route in state.routes if route]
    while len(state.routes) < len(state.data.vehicles):
        state.routes.append([])
    return state


def random_removal(state: ALNSState, rng: np.random.Generator) -> ALNSState:
    destroyed = state.copy()
    assigned = [employee_id for route in destroyed.routes for employee_id in route]
    if not assigned:
        return destroyed

    remove_count = max(1, int(math.ceil(len(assigned) * 0.25)))
    to_remove = set(rng.choice(assigned, size=min(remove_count, len(assigned)), replace=False).tolist())

    for route in destroyed.routes:
        for employee_id in list(route):
            if employee_id in to_remove:
                route.remove(employee_id)
                destroyed.unassigned.append(employee_id)

    return remove_empty_routes(destroyed)


def route_removal(state: ALNSState, rng: np.random.Generator) -> ALNSState:
    destroyed = state.copy()
    candidates = [(idx, route) for idx, route in enumerate(destroyed.routes) if route]
    if not candidates:
        return destroyed

    route_idx, route = max(candidates, key=lambda item: len(item[1]))
    remove_size = max(1, len(route) // 2)
    start = int(rng.integers(0, len(route) - remove_size + 1))
    removed = route[start : start + remove_size]
    del route[start : start + remove_size]
    destroyed.unassigned.extend(removed)
    destroyed.routes[route_idx] = route
    return remove_empty_routes(destroyed)


def greedy_repair(state: ALNSState, rng: np.random.Generator) -> ALNSState:
    repaired = state.copy()
    rng.shuffle(repaired.unassigned)
    repaired.unassigned.sort(
        key=lambda employee_id: (
            sharing_limit(repaired.data.employees_by_id[employee_id]),
            int(repaired.data.employees_by_id[employee_id].priority),
            repaired.data.employees_by_id[employee_id].earliest_pickup,
            repaired.data.employees_by_id[employee_id].latest_drop,
        )
    )

    attempts_without_progress = 0
    while repaired.unassigned and attempts_without_progress < len(repaired.unassigned):
        employee_id = repaired.unassigned.pop(0)
        vehicle_idx, position, _ = best_insertion(repaired, employee_id)
        if vehicle_idx is None:
            repaired.unassigned.append(employee_id)
            attempts_without_progress += 1
            continue
        repaired.routes[vehicle_idx].insert(position, employee_id)
        attempts_without_progress = 0

    return remove_empty_routes(repaired)


def regret_repair(state: ALNSState, rng: np.random.Generator) -> ALNSState:
    repaired = state.copy()
    rng.shuffle(repaired.unassigned)
    repaired.unassigned.sort(
        key=lambda employee_id: (
            sharing_limit(repaired.data.employees_by_id[employee_id]),
            int(repaired.data.employees_by_id[employee_id].priority),
            repaired.data.employees_by_id[employee_id].earliest_pickup,
            repaired.data.employees_by_id[employee_id].latest_drop,
        )
    )

    attempts_without_progress = 0
    while repaired.unassigned and attempts_without_progress < len(repaired.unassigned):
        best_choice = None
        for employee_id in repaired.unassigned:
            scores: list[tuple[float, int, int]] = []
            for vehicle_idx, route in enumerate(repaired.routes):
                for position in range(len(route) + 1):
                    candidate = repaired.copy()
                    candidate.routes[vehicle_idx].insert(position, employee_id)
                    candidate.unassigned.remove(employee_id)
                    if not evaluate_route(candidate.routes[vehicle_idx], candidate.data.vehicles[vehicle_idx], candidate.data)["feasible"]:
                        continue
                    scores.append((candidate.objective(), vehicle_idx, position))
            if not scores:
                continue
            scores.sort(key=lambda item: item[0])
            best_score = scores[0][0]
            second_score = scores[1][0] if len(scores) > 1 else scores[0][0] + 10_000.0
            regret = second_score - best_score
            candidate_choice = (regret, best_score, employee_id, scores[0][1], scores[0][2])
            if best_choice is None or candidate_choice > best_choice:
                best_choice = candidate_choice

        if best_choice is None:
            attempts_without_progress += 1
            continue

        _, _, employee_id, vehicle_idx, position = best_choice
        repaired.unassigned.remove(employee_id)
        repaired.routes[vehicle_idx].insert(position, employee_id)
        attempts_without_progress = 0

    return remove_empty_routes(repaired)


def build_route_summary(state: ALNSState) -> dict[str, Any]:
    evaluation = evaluate_state(state)
    routes = []

    for vehicle, route, metrics in zip(state.data.vehicles, state.routes, evaluation["route_details"], strict=False):
        if not route:
            continue
        stops = [
            {
                "node": f"P_{employee_id}",
                "kind": "pickup",
                "time_min": int(round(metrics["employee_times"][employee_id]["pickup"])),
            }
            for employee_id in route
        ]
        stops.append(
            {
                "node": "OFFICE_END",
                "kind": "office_end",
                "time_min": int(round(metrics["office_time"])),
            }
        )

        routes.append(
            {
                "vehicle_id": vehicle.vehicle_id,
                "category": vehicle.category,
                "capacity": vehicle.capacity,
                "distance_km": round(metrics["route_cost"] / max(vehicle.cost_per_km, 1e-9), 3),
                "route_cost": round(metrics["route_cost"], 2),
                "route_time_min": round(metrics["route_time"], 2),
                "stops": stops,
            }
        )

    total_baseline_cost = sum(employee.baseline_cost for employee in state.data.employees)
    total_baseline_time = sum(employee.baseline_time_min for employee in state.data.employees)
    return {
        "status": "optimal_or_feasible" if not state.unassigned else "best_effort",
        "employees": len(state.data.employees),
        "vehicles": len(state.data.vehicles),
        "total_baseline_cost": round(total_baseline_cost, 2),
        "total_baseline_time_min": round(total_baseline_time, 2),
        "optimized_cost": round(evaluation["total_cost"], 2),
        "optimized_employee_time_min": round(evaluation["total_employee_time"], 2),
        "cost_savings": round(total_baseline_cost - evaluation["total_cost"], 2),
        "cost_savings_pct": round(((total_baseline_cost - evaluation["total_cost"]) / total_baseline_cost * 100.0) if total_baseline_cost else 0.0, 2),
        "time_savings": round(total_baseline_time - evaluation["total_employee_time"], 2),
        "time_savings_pct": round(((total_baseline_time - evaluation["total_employee_time"]) / total_baseline_time * 100.0) if total_baseline_time else 0.0, 2),
        "dropped_employees": sorted(state.unassigned),
        "routes": routes,
        "objective": round(evaluation["objective"], 2),
        "penalty": round(evaluation["penalty"], 2),
        "metadata": state.data.metadata,
    }


def solve_case(path: Path, runtime_seconds: int = 30, seed: int = 42) -> dict[str, Any]:
    data = parse_workbook(path)
    data.office_lat = data.employees[0].drop_lat
    data.office_lng = data.employees[0].drop_lng
    data.employees_by_id = {employee.employee_id: employee for employee in data.employees}
    rng = np.random.default_rng(seed)

    init = build_initial_state(data)
    init = greedy_repair(init, rng)

    alns = ALNS(rng)
    alns.add_destroy_operator(random_removal)
    alns.add_destroy_operator(route_removal)
    alns.add_repair_operator(greedy_repair)
    alns.add_repair_operator(regret_repair)

    num_iterations = max(1, runtime_seconds * 150)
    select = RouletteWheel([5, 2, 1, 0.5], 0.8, len(alns.destroy_operators), len(alns.repair_operators))
    accept = SimulatedAnnealing.autofit(init.objective(), 0.05, 0.50, num_iterations)
    result = alns.iterate(init, select, accept, MaxRuntime(runtime_seconds))

    return build_route_summary(result.best_state)


def summarize_result(result: dict[str, Any]) -> str:
    if result["status"] == "best_effort":
        header = f"best_effort ({', '.join(result['dropped_employees'])} dropped)"
    else:
        header = result["status"]

    lines = [
        f"{header}",
        f"  optimized cost: {result['optimized_cost']} vs baseline {result['total_baseline_cost']} (savings {result['cost_savings']} / {result['cost_savings_pct']}%)",
        f"  optimized employee time: {result['optimized_employee_time_min']} vs baseline {result['total_baseline_time_min']} (savings {result['time_savings']} / {result['time_savings_pct']}%)",
    ]
    if result["dropped_employees"]:
        lines.append(f"  dropped employees: {', '.join(result['dropped_employees'])}")
    for route in result["routes"]:
        stop_text = " -> ".join(f"{stop['node']}[{stop['time_min']}m]" for stop in route["stops"])
        lines.append(f"  {route['vehicle_id']}: {stop_text}")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Solve corporate mobility testcases with ALNS")
    parser.add_argument("--input", type=Path, default=Path("TestCases"), help="Folder containing testcase .xlsx files")
    parser.add_argument("--output", type=Path, default=Path("results_alns.json"), help="Path to write structured JSON results")
    parser.add_argument("--runtime", type=int, default=30, help="Per-testcase runtime limit in seconds")
    parser.add_argument("--seed", type=int, default=42, help="Random seed")
    args = parser.parse_args()

    input_path = args.input
    if input_path.is_file():
        workbook_paths = [input_path]
    else:
        workbook_paths = sorted(input_path.glob("*.xlsx"))

    results: list[dict[str, Any]] = []
    for workbook_path in workbook_paths:
        result = solve_case(workbook_path, runtime_seconds=args.runtime, seed=args.seed)
        results.append(result)
        print(summarize_result(result))
        print()

    args.output.write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()