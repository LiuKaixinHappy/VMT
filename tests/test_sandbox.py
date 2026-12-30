"""Checks with hand-computable timelines. No Docker required."""
from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"runner"))
from sandbox import arrivals, configuration, evaluate, experiments, percentile, profiles, trial
from sandbox_html import dashboard
from sandbox_tables import tables


def sample(roi=False):
    tasks = ["a", "b"] * 2
    runs = {}
    cfg = dict(rr_cycles=[50, 300], seeds=[1, 2], samples=1000, warmup=0,
               arrival="burst", loads=[.2, .9, 1., 1.5], slo_us=1e6)
    for tag, mode, batch, quantum in experiments(tasks, [4], cfg):
        n = len(batch)
        if mode == "smt":
            continue
        ticks = 500 * ({"solo":10, "fifo":100, "vmt":80, "rr":90, "ideal":60}[mode])
        barrier = (5000 if mode != "solo" else 3000) if roi else 0
        jobs = []
        for i, name in enumerate(batch):
            proc = dict(index=i, pid=101+i, program=name, insts=10, elf_sha256=name,
                        stdout_sha256=name, stderr_sha256="",
                        first_grant_tick=barrier+(500 if roi else 0)+(0 if i < 2 else 4000))
            end = ticks if n == 1 or i == 3 else (i+1)*5000
            if roi:
                proc.update(roi_start_pc="0x4",roi_end_pc="0x20",roi_start_tick=barrier-500,
                            pre_insts=5,roi_end_tick=barrier+end)
            else:
                proc["exit_tick"] = end
            jobs.append(proc)
        run = dict(mode=mode, n=n, cycles=ticks//500+int(not roi), switches=0, free_regs="budget",
                   insts=n*10, l2_misses=0, running_slots=1, switch_slots=0, rms_slots=0,
                   drain_slots=0, processes=jobs)
        if roi:
            run.update(roi_start="0xff410110", roi_end="0xff400110", barrier_tick=barrier)
        runs[tag] = run
    return dict(runs=runs, workload="a </script> & b", raw="raw/001"), tasks, cfg


class SettingsTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)

    def config(self, **options):
        (self.path/"sandbox.json").write_text(json.dumps(options))
        return configuration(self.path)

    def test_defaults_and_overrides(self):
        self.assertEqual(configuration(self.path)["samples"], 10000)
        cfg = self.config(rr_cycles=[2, 1], rates_qps=[200, 100], slo_us=.2)
        self.assertEqual(cfg["rr_cycles"], [1, 2])
        self.assertEqual(cfg["rates_qps"], [100, 200])
        self.assertNotIn("loads", cfg)

    def test_invalid(self):
        for options in (dict(rr_cycles=[]), dict(slo_us=True), dict(rr_cycles=[-1]), dict(warmup=3),
                        dict(samples=8), dict(sample=3000), dict(seeds=[1,1]), dict(loads=[0]),
                        dict(arrival="trace"), dict(loads=[.1], rates_qps=[100]), dict(slo_us=float("nan")),
                        dict(arrival="trace",trace_us="../times.json")):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.config(**options)

    def test_trace_preserves_shape_and_ties(self):
        args = dict(arrival="trace", trace_us="times.json", samples=1000, warmup=0)
        path = self.path/"times.json"
        for invalid in ([0]*1000, [0,1], [1,0]+list(range(998))):
            path.write_text(json.dumps(invalid))
            with self.assertRaises(ValueError):
                self.config(**args)
        path.write_text(json.dumps([i//2 for i in range(1000)]))
        cfg = self.config(**args)
        self.assertEqual(cfg["seeds"], [None])
        t = arrivals(cfg,4,None)
        self.assertEqual(t[0], t[1])
        self.assertAlmostEqual(t[-1], 999)

    def test_job_identity_includes_args(self):
        tasks = [{"elf":"A","args":[x]} for x in ("a","b","a","b")]
        plan = list(experiments(tasks,[4],configuration(self.path)))
        self.assertEqual([tag for tag,mode,_,_ in plan if mode=="solo"], ["solo0","solo1"])
        self.assertEqual(len(plan), 8)
        self.assertEqual(len(list(experiments(tasks,[4],None))), 3)


class ModelTests(unittest.TestCase):
    def test_quantile(self):
        self.assertEqual(percentile(list(range(1,101)),99),99)
        self.assertEqual(percentile([1,2,3,4],99),4)

    def test_open_loop_and_warmup_backlog(self):
        jobs = [dict(wait_cycles=0, latency_cycles=x, solo_cycles=50) for x in [80,100]]
        # First pair admitted at 30, released at 130. Second pair queued at 40 and 50.
        r = trial([0,30,40,50],2,jobs,100,.085)
        self.assertAlmostEqual(r["p50_us"],170/2000)
        self.assertAlmostEqual(r["p99_us"],180/2000)
        self.assertAlmostEqual(r["p99_wait_us"],90/2000)
        self.assertAlmostEqual(r["p99_slowdown"],3.6)
        self.assertEqual(r["met_pct"],50)
        self.assertAlmostEqual(r["completed_qps"], 4e9/190)

    def test_paths(self):
        _, _, cfg = sample()
        a = arrivals(cfg,4,123)
        self.assertEqual(a,arrivals(cfg,4,123))
        self.assertNotEqual(a,arrivals(cfg,4,456))
        self.assertEqual(a[:4], [0]*4)
        cfg["arrival"] = "poisson"
        points = arrivals(cfg,4,123)
        self.assertTrue(all(x<y for x,y in zip(points, points[1:])))

    def test_stability_gate_and_readback(self):
        row, tasks, cfg = sample()
        data = evaluate(row,tasks,4,cfg)
        fifo, vmt = data["metrics"][:2]
        self.assertEqual(fifo["slo_qps"], .9*fifo["service_qps"])
        self.assertEqual(vmt["slo_qps"], fifo["service_qps"])
        self.assertEqual(len(data["trials"]), 40)
        self.assertEqual(len(data["sweep"]), 20)
        for point in data["sweep"]:
            samples = [r for r in data["trials"] if r["policy"] == point["policy"]
                       and r["offered_qps"] == point["offered_qps"]]
            self.assertEqual(point["p99_us"], max(r["p99_us"] for r in samples))
        row["sandbox"] = {"4":data}
        self.assertEqual([len(items) for _,_,items in tables([row])], [5,20,20,40])
        page = dashboard([row],[4],cfg,[])
        self.assertNotIn(row["workload"],page)
        self.assertIn("a &lt;/script&gt; &amp; b",page)
        cfg["slo_us"] = .000001
        self.assertTrue(all(m["slo_qps"] is None for m in evaluate(row,tasks,4,cfg)["metrics"]))

    def test_roi_offsets_and_equal_work(self):
        row, tasks, cfg = sample(True)
        metrics, jobs = profiles(row,tasks,4,cfg)
        self.assertEqual(jobs[2]["wait_cycles"],8)
        self.assertEqual(jobs[0]["wait_cycles"],0)
        self.assertEqual(jobs[3]["slowdown"],10)
        self.assertEqual(metrics[1]["earlier"],1)
        self.assertEqual(metrics[1]["max_slowdown"],8)
        for tag, field in (("solo0","insts"), ("rr50_4","stdout_sha256"),
                           ("ideal4","roi_end_pc"),("vmt4","roi_start_tick")):
            bad = deepcopy(row)
            bad["runs"][tag]["processes"][0][field] = "wrong"
            with self.subTest(tag=tag), self.assertRaisesRegex(ValueError,field):
                profiles(bad,tasks,4,cfg)

    def test_failed_comparison_is_visible(self):
        row, _, cfg = sample()
        page = dashboard([row],[4],cfg,[1])
        self.assertIn("对照不完整", page)
        self.assertNotIn('data-group="0"',page)
