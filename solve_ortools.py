from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import json
import math
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from ortools.constraint_solver import pywrapcp, routing_enums_pb2


EARTH_RADIUS_KM = 6371.0
OBJECTIVE_SCALE = 1_000_000
DROP_PENALTY = 1_000_000_000


@dataclasses.dataclass(frozen=True)
class Employee:
    employee_id: str
    priority: int
    pickup_lat: float
    pickup_lng: float
    drop_lat: float
    drop_lng: float
    earliest_pickup: int
    latest_drop: int
    vehicle_preference: str
    sharing_preference: str
    baseline_cost: float
    baseline_time_min: float


@dataclasses.dataclass(frozen=True)
class Vehicle:
    vehicle_id: str
    fuel_type: str
    vehicle_type: str
    capacity: int
    cost_per_km: float
    avg_speed_kmph: float
    current_lat: float
    current_lng: float
    available_from: int
    category: str


@dataclasses.dataclass(frozen=True)
class Node:
    kind: str
    label: str
    lat: float
    lng: float
    ready_time: int
    due_time: int
    passenger_demand: int
    employee_id: str | None = None


@dataclasses.dataclass
class ProblemData:
    employees: list[Employee]
    vehicles: list[Vehicle]
    metadata: dict[str, Any]


def parse_time_value(value: Any) -> int:
    if value is None or value == "":
        return 0
    if isinstance(value, dt.datetime):
        value = value.time()
    if isinstance(value, dt.time):
        return value.hour * 60 + value.minute
    if isinstance(value, (int, float)):
        if value < 1:
            return int(round(value * 24 * 60))
        return int(round(value))
    text = str(value).strip()
    if not text:
        return 0
    try:
        parsed = dt.time.fromisoformat(text)
        return parsed.hour * 60 + parsed.minute
    except ValueError:
        pass
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            parsed_dt = dt.datetime.strptime(text, fmt)
            return parsed_dt.hour * 60 + parsed_dt.minute
        except ValueError:
            continue
    raise ValueError(f"Unsupported time value: {value!r}")


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    lat1_rad = math.radians(lat1)
    lat2_rad = math.radians(lat2)
    dlat = lat2_rad - lat1_rad
    dlng = math.radians(lng2 - lng1)
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(dlng / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def parse_workbook(path: Path) -> ProblemData:
    workbook = load_workbook(path, data_only=True, read_only=True)

    employees_sheet = workbook["employees"]
    vehicles_sheet = workbook["vehicles"]
    baseline_sheet = workbook["baseline"]
    metadata_sheet = workbook["metadata"]

    employee_rows = [tuple(row) for row in employees_sheet.iter_rows(values_only=True)]
    vehicle_rows = [tuple(row) for row in vehicles_sheet.iter_rows(values_only=True)]
    baseline_rows = [tuple(row) for row in baseline_sheet.iter_rows(values_only=True)]
    metadata_rows = [tuple(row) for row in metadata_sheet.iter_rows(values_only=True)]

    employee_header = employee_rows[0]
    vehicle_header = vehicle_rows[0]

    baseline_map = {
        str(row[0]): {"baseline_cost": float(row[1]), "baseline_time_min": float(row[2])}
        for row in baseline_rows[1:]
        if row and row[0] is not None
    }

    employees: list[Employee] = []
    for row in employee_rows[1:]:
        if not row or row[0] is None:
            continue
        item = dict(zip(employee_header, row, strict=False))
        baseline = baseline_map.get(str(item["employee_id"]), {"baseline_cost": 0.0, "baseline_time_min": 0.0})
        employees.append(
            Employee(
                employee_id=str(item["employee_id"]),
                priority=int(float(item["priority"])),
                pickup_lat=float(item["pickup_lat"]),
                pickup_lng=float(item["pickup_lng"]),
                drop_lat=float(item["drop_lat"]),
                drop_lng=float(item["drop_lng"]),
                earliest_pickup=parse_time_value(item["earliest_pickup"]),
                latest_drop=parse_time_value(item["latest_drop"]),
                vehicle_preference=str(item["vehicle_preference"]).strip().lower(),
                sharing_preference=str(item["sharing_preference"]).strip().lower(),
                baseline_cost=baseline["baseline_cost"],
                baseline_time_min=baseline["baseline_time_min"],
            )
        )

    vehicles: list[Vehicle] = []
    for row in vehicle_rows[1:]:
        if not row or row[0] is None:
            continue
        item = dict(zip(vehicle_header, row, strict=False))
        vehicles.append(
            Vehicle(
                vehicle_id=str(item["vehicle_id"]),
                fuel_type=str(item["fuel_type"]).strip().lower(),
                vehicle_type=str(item["vehicle_type"]).strip().lower(),
                capacity=int(float(item["capacity"])),
                cost_per_km=float(item["cost_per_km"]),
                avg_speed_kmph=float(item["avg_speed_kmph"]),
                current_lat=float(item["current_lat"]),
                current_lng=float(item["current_lng"]),
                available_from=parse_time_value(item["available_from"]),
                category=str(item["category"]).strip().lower(),
            )
        )

    metadata: dict[str, Any] = {}
    for row in metadata_rows[1:]:
        if not row or row[0] is None:
            continue
        metadata[str(row[0])] = row[1]

    return ProblemData(employees=employees, vehicles=vehicles, metadata=metadata)


def build_nodes(data: ProblemData) -> tuple[list[Node], dict[str, int], list[int], list[int]]:
    office_lat = data.employees[0].drop_lat
    office_lng = data.employees[0].drop_lng
    max_latest_drop = max(employee.latest_drop for employee in data.employees)
    horizon = max(max_latest_drop, max(vehicle.available_from for vehicle in data.vehicles)) + 240

    nodes: list[Node] = []
    start_indices: list[int] = []
    pickup_indices: dict[str, int] = {}
    delivery_indices: dict[str, int] = {}

    for vehicle in data.vehicles:
        start_indices.append(len(nodes))
        nodes.append(
            Node(
                kind="vehicle_start",
                label=vehicle.vehicle_id,
                lat=vehicle.current_lat,
                lng=vehicle.current_lng,
                ready_time=vehicle.available_from,
                due_time=horizon,
                passenger_demand=0,
            )
        )

    office_end_index = len(nodes)
    nodes.append(
        Node(
            kind="office_end",
            label="OFFICE_END",
            lat=office_lat,
            lng=office_lng,
            ready_time=0,
            due_time=horizon,
            passenger_demand=0,
        )
    )

    for employee in data.employees:
        pickup_indices[employee.employee_id] = len(nodes)
        nodes.append(
            Node(
                kind="pickup",
                label=f"P_{employee.employee_id}",
                lat=employee.pickup_lat,
                lng=employee.pickup_lng,
                ready_time=employee.earliest_pickup,
                due_time=employee.latest_drop,
                passenger_demand=1,
                employee_id=employee.employee_id,
            )
        )
        delivery_indices[employee.employee_id] = len(nodes)
        nodes.append(
            Node(
                kind="delivery",
                label=f"D_{employee.employee_id}",
                lat=employee.drop_lat,
                lng=employee.drop_lng,
                ready_time=0,
                due_time=employee.latest_drop,
                passenger_demand=-1,
                employee_id=employee.employee_id,
            )
        )

    node_lookup = {
        **{f"pickup:{employee_id}": index for employee_id, index in pickup_indices.items()},
        **{f"delivery:{employee_id}": index for employee_id, index in delivery_indices.items()},
        "office_end": office_end_index,
    }
    end_indices = [office_end_index for _ in data.vehicles]
    return nodes, node_lookup, start_indices, end_indices


def build_distance_matrix(nodes: list[Node]) -> list[list[int]]:
    matrix: list[list[int]] = []
    for from_node in nodes:
        row: list[int] = []
        for to_node in nodes:
            row.append(int(round(haversine_km(from_node.lat, from_node.lng, to_node.lat, to_node.lng) * 1000)))
        matrix.append(row)
    return matrix


def allowed_vehicles_for_employee(employee: Employee, vehicles: list[Vehicle]) -> list[int]:
    allowed: list[int] = []
    for index, vehicle in enumerate(vehicles):
        if employee.vehicle_preference == "premium":
            if vehicle.category == "premium":
                allowed.append(index)
        elif employee.vehicle_preference == "normal":
            if vehicle.category in {"premium", "normal"}:
                allowed.append(index)
        else:
            allowed.append(index)
    return allowed or list(range(len(vehicles)))


def solve_case(path: Path, time_limit_seconds: int = 15) -> dict[str, Any]:
    data = parse_workbook(path)
    nodes, node_lookup, start_indices, end_indices = build_nodes(data)
    distance_matrix = build_distance_matrix(nodes)

    num_vehicles = len(data.vehicles)
    manager = pywrapcp.RoutingIndexManager(len(nodes), num_vehicles, start_indices, end_indices)
    routing = pywrapcp.RoutingModel(manager)

    min_speed = min(vehicle.avg_speed_kmph for vehicle in data.vehicles)
    max_arc_distance_km = max(max(row) for row in distance_matrix) / 1000.0 or 1.0
    max_cost_per_km = max(vehicle.cost_per_km for vehicle in data.vehicles)
    max_arc_cost = max_arc_distance_km * max_cost_per_km or 1.0
    max_arc_time = (max_arc_distance_km / min_speed) * 60.0 or 1.0
    cost_weight = float(data.metadata.get("objective_cost_weight", 0.7))
    time_weight = float(data.metadata.get("objective_time_weight", 0.3))

    time_callback_indices: list[int] = []
    for vehicle_id, vehicle in enumerate(data.vehicles):
        def cost_callback(from_index: int, to_index: int, *, _vehicle=vehicle) -> int:
            from_node = manager.IndexToNode(from_index)
            to_node = manager.IndexToNode(to_index)
            distance_km = distance_matrix[from_node][to_node] / 1000.0
            monetary_cost = distance_km * _vehicle.cost_per_km
            travel_minutes = (distance_km / _vehicle.avg_speed_kmph) * 60.0
            normalized = (cost_weight * (monetary_cost / max_arc_cost)) + (time_weight * (travel_minutes / max_arc_time))
            return int(round(normalized * OBJECTIVE_SCALE))

        def time_callback(from_index: int, to_index: int, *, _vehicle=vehicle) -> int:
            from_node = manager.IndexToNode(from_index)
            to_node = manager.IndexToNode(to_index)
            distance_km = distance_matrix[from_node][to_node] / 1000.0
            return max(1, int(math.ceil((distance_km / _vehicle.avg_speed_kmph) * 60.0)))

        routing.SetArcCostEvaluatorOfVehicle(routing.RegisterTransitCallback(cost_callback), vehicle_id)
        time_callback_indices.append(routing.RegisterTransitCallback(time_callback))

    time_dimension_name = "Time"
    routing.AddDimensionWithVehicleTransits(
        time_callback_indices,
        30,
        max(node.due_time for node in nodes) + 240,
        False,
        time_dimension_name,
    )
    time_dimension = routing.GetDimensionOrDie(time_dimension_name)

    def load_callback(from_index: int) -> int:
        node_index = manager.IndexToNode(from_index)
        return nodes[node_index].passenger_demand

    load_dimension_name = "Load"
    routing.AddDimensionWithVehicleCapacity(
        routing.RegisterUnaryTransitCallback(load_callback),
        0,
        [vehicle.capacity for vehicle in data.vehicles],
        True,
        load_dimension_name,
    )
    load_dimension = routing.GetDimensionOrDie(load_dimension_name)

    for employee in data.employees:
        pickup_node = node_lookup[f"pickup:{employee.employee_id}"]
        delivery_node = node_lookup[f"delivery:{employee.employee_id}"]
        pickup_index = manager.NodeToIndex(pickup_node)
        delivery_index = manager.NodeToIndex(delivery_node)

        routing.solver().Add(routing.VehicleVar(pickup_index) == routing.VehicleVar(delivery_index))
        routing.solver().Add(time_dimension.CumulVar(pickup_index) <= time_dimension.CumulVar(delivery_index))

        routing.AddDisjunction([pickup_index], DROP_PENALTY)
        routing.AddDisjunction([delivery_index], DROP_PENALTY)
        time_dimension.CumulVar(pickup_index).SetRange(employee.earliest_pickup, employee.latest_drop)
        time_dimension.CumulVar(delivery_index).SetRange(employee.earliest_pickup, employee.latest_drop)

    for vehicle_id in range(num_vehicles):
        start_index = routing.Start(vehicle_id)
        end_index = routing.End(vehicle_id)
        available_from = data.vehicles[vehicle_id].available_from
        time_dimension.CumulVar(start_index).SetRange(available_from, time_dimension.CumulVar(start_index).Max())
        time_dimension.CumulVar(end_index).SetRange(0, time_dimension.CumulVar(end_index).Max())
        routing.AddVariableMinimizedByFinalizer(time_dimension.CumulVar(start_index))
        routing.AddVariableMinimizedByFinalizer(time_dimension.CumulVar(end_index))

    search_parameters = pywrapcp.DefaultRoutingSearchParameters()
    search_parameters.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PARALLEL_CHEAPEST_INSERTION
    search_parameters.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    search_parameters.time_limit.FromSeconds(time_limit_seconds)
    search_parameters.log_search = False

    solution = routing.SolveWithParameters(search_parameters)
    if solution is None:
        return {
            "test_case": path.name,
            "status": "no_solution",
            "employees": len(data.employees),
            "vehicles": len(data.vehicles),
        }

    routes: list[dict[str, Any]] = []
    served_employees: set[str] = set()
    employee_times: dict[str, dict[str, int]] = {}
    optimized_route_time_min = 0
    optimized_cost = 0.0

    for vehicle_id, vehicle in enumerate(data.vehicles):
        if not routing.IsVehicleUsed(solution, vehicle_id):
            continue
        index = routing.Start(vehicle_id)
        route_stops: list[dict[str, Any]] = []
        route_distance_km = 0.0
        route_cost = 0.0
        route_start_time = int(solution.Min(time_dimension.CumulVar(index)))
        while not routing.IsEnd(index):
            node_index = manager.IndexToNode(index)
            node = nodes[node_index]
            route_stops.append(
                {
                    "node": node.label,
                    "kind": node.kind,
                    "time_min": int(solution.Min(time_dimension.CumulVar(index))),
                    "load": int(solution.Value(load_dimension.CumulVar(index))),
                }
            )
            if node.employee_id is not None:
                employee_times.setdefault(node.employee_id, {})[node.kind] = int(solution.Min(time_dimension.CumulVar(index)))

            previous_index = index
            index = solution.Value(routing.NextVar(index))
            previous_node = manager.IndexToNode(previous_index)
            next_node = manager.IndexToNode(index)
            route_distance_km += distance_matrix[previous_node][next_node] / 1000.0
            route_cost += (distance_matrix[previous_node][next_node] / 1000.0) * vehicle.cost_per_km

        end_time = int(solution.Min(time_dimension.CumulVar(index)))
        end_node = nodes[manager.IndexToNode(index)]
        route_stops.append(
            {
                "node": end_node.label,
                "kind": end_node.kind,
                "time_min": end_time,
                "load": int(solution.Value(load_dimension.CumulVar(index))),
            }
        )

        for employee_id, times in employee_times.items():
            if "pickup" in times and "delivery" in times and employee_id not in served_employees:
                served_employees.add(employee_id)

        optimized_route_time_min += max(0, end_time - route_start_time)
        optimized_cost += route_cost
        routes.append(
            {
                "vehicle_id": vehicle.vehicle_id,
                "category": vehicle.category,
                "capacity": vehicle.capacity,
                "distance_km": round(route_distance_km, 3),
                "route_cost": round(route_cost, 2),
                "route_time_min": max(0, end_time - route_start_time),
                "stops": route_stops,
            }
        )

    total_baseline_cost = sum(employee.baseline_cost for employee in data.employees)
    total_baseline_time = sum(employee.baseline_time_min for employee in data.employees)

    optimized_employee_time = 0.0
    for employee in data.employees:
        times = employee_times.get(employee.employee_id)
        if times and "pickup" in times and "delivery" in times:
            optimized_employee_time += max(0, times["delivery"] - times["pickup"])

    dropped = [employee.employee_id for employee in data.employees if employee.employee_id not in employee_times or "pickup" not in employee_times[employee.employee_id] or "delivery" not in employee_times[employee.employee_id]]

    return {
        "test_case": path.name,
        "status": "optimal_or_feasible",
        "employees": len(data.employees),
        "vehicles": len(data.vehicles),
        "total_baseline_cost": round(total_baseline_cost, 2),
        "total_baseline_time_min": round(total_baseline_time, 2),
        "optimized_cost": round(optimized_cost, 2),
        "optimized_employee_time_min": round(optimized_employee_time, 2),
        "optimized_route_time_min": round(optimized_route_time_min, 2),
        "cost_savings": round(total_baseline_cost - optimized_cost, 2),
        "cost_savings_pct": round(((total_baseline_cost - optimized_cost) / total_baseline_cost * 100.0) if total_baseline_cost else 0.0, 2),
        "time_savings": round(total_baseline_time - optimized_employee_time, 2),
        "time_savings_pct": round(((total_baseline_time - optimized_employee_time) / total_baseline_time * 100.0) if total_baseline_time else 0.0, 2),
        "dropped_employees": dropped,
        "routes": routes,
        "metadata": data.metadata,
    }


def summarize_result(result: dict[str, Any]) -> str:
    if result["status"] == "no_solution":
        return f"{result['test_case']}: no feasible solution found"
    lines = [
        f"{result['test_case']}: {result['status']}",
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
    parser = argparse.ArgumentParser(description="Solve corporate mobility test cases with Google OR-Tools")
    parser.add_argument("--input", type=Path, default=Path("TestCases"), help="Folder containing testcase .xlsx files")
    parser.add_argument("--output", type=Path, default=Path("results.json"), help="Path to write structured JSON results")
    parser.add_argument("--time-limit", type=int, default=15, help="Per-testcase OR-Tools time limit in seconds")
    args = parser.parse_args()

    input_path = args.input
    if input_path.is_file():
        workbook_paths = [input_path]
    else:
        workbook_paths = sorted(input_path.glob("*.xlsx"))

    results: list[dict[str, Any]] = []
    for workbook_path in workbook_paths:
        result = solve_case(workbook_path, time_limit_seconds=args.time_limit)
        results.append(result)
        print(summarize_result(result))
        print()

    args.output.write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()