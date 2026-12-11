# Latency benchmark

Measures the p99 latency of [Apache Iggy](https://iggy.apache.org) with the
[OpenMessaging Benchmark](https://github.com/openmessaging/benchmark).

| File | What it is |
|---|---|
| `driver-iggy/` | The Apache Iggy driver for the benchmark; see [its README](driver-iggy/README.md) |
| `workloads/latency-under-5ms.yaml` | The latency workload |
| `FRAMEWORK_CHANGES.md` | The two lines to add to the benchmark so it builds the driver |

## Run it

```bash
git clone https://github.com/laserdata/use-cases
git clone https://github.com/openmessaging/benchmark
cp -R use-cases/latency-benchmark/driver-iggy benchmark/
cp use-cases/latency-benchmark/workloads/latency-under-5ms.yaml benchmark/workloads/
cd benchmark
```

Make the changes in `FRAMEWORK_CHANGES.md`, build the benchmark as its README explains, then start
Iggy and run the workload as shown in [`driver-iggy/README.md`](driver-iggy/README.md).
