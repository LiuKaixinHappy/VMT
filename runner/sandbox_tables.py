"""Column order shared by the CSV writer and the independent read-back check."""
TABLES = {
    "metrics": "policy tag cycles speedup service_qps ipc l2_mpki running_pct transfer_pct drain_pct "
               "switches mean_wait_us mean_us max_us mean_slowdown max_slowdown earlier later slo_qps",
    "requests": "policy index program solo_tag solo_cycles wait_cycles latency_cycles slowdown delta_vs_fifo_cycles",
    "sweep": "policy offered_qps stable passed completed_qps met_pct p50_us p95_us p99_us p99_wait_us p99_slowdown",
    "trials": "policy offered_qps seed completed_qps p50_us p95_us p99_us p99_wait_us p99_slowdown met_pct",
}


def tables(results):
    for key, columns in TABLES.items():
        records = []
        for row in results:
            for n, data in row.get("sandbox", {}).items():
                for values in data[key]:
                    records.append(dict(workload=row["workload"], n=n, slo_us=data["slo_us"], **values))
        yield f"sandbox_{key}.csv", ["workload", "n", "slo_us", *columns.split()], records
