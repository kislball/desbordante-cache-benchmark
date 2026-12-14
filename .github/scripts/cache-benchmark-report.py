#!/usr/bin/env python3
"""Summarize a completed cache benchmark run from GitHub Actions job timings."""

import argparse
import datetime as dt
import json
import re
import statistics
import subprocess
import sys

FIELDS = ("Total", "Setup", "Configure", "Build", "Test", "Other")


def api(*args):
    return subprocess.check_output(["gh", "api", *args], text=True)


def timestamp(value):
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


def elapsed(start, end):
    return int((timestamp(end) - timestamp(start)).total_seconds())


def timings(job):
    steps = {step["name"]: step for step in job["steps"]}
    total = elapsed(job["started_at"], job["completed_at"])
    setup = elapsed(job["started_at"], steps["Configure"]["started_at"])
    phases = tuple(
        elapsed(steps[name]["started_at"], steps[name]["completed_at"])
        for name in ("Configure", "Build", "Test")
    )
    return (total, setup, *phases, total - setup - sum(phases))


def duration(seconds):
    return f"{seconds // 60}m {seconds % 60:02d}s"


def log_metadata(log):
    image = re.search(r"Z Runner image: ([^;]+);", log)
    compiler = re.search(r"Z Compiler SHA256: ([a-f0-9]{64})", log) or re.search(
        r"Z ([a-f0-9]{64})\s+\S*g\+\+-14\s*$", log, re.M
    )
    vcpkg = re.search(r"Z vcpkg packages restored: (\d+); packages built: (\d+)", log)
    ccache = re.search(r"Z\s*Hits:\s+(\d+)\s*/\s*(\d+)", log)
    return tuple(m.groups() if m else () for m in (image, compiler, vcpkg, ccache))


def runner_cpu(log):
    cpu = re.search(r"Z Runner CPU model: ([^\r\n]+)", log)
    target = re.search(r"Z (?:GCC|Compiler) native target: (.*?) \(sha256=([a-f0-9]{64})\)", log)
    native = re.search(r"Z DESBORDANTE_BUILD_NATIVE: (ON|OFF)\b", log)
    if cpu and target and native:
        return cpu[1], target[1], target[2][:12], native[1]
    return ()


def render(run, jobs, get_log):
    print("# Desbordante Release CI cache benchmark")
    print(f"\n[GitHub Actions run]({run['html_url']}) · {run['status']}: {run.get('conclusion') or 'not yet concluded'}")
    print("\nJob runtime excludes queue time. Setup includes checkout, tools, dependency preparation before CMake, and cache restores. Other includes verification and runner cleanup.")
    ccache_only = run.get("path", "").split("@", 1)[0].endswith("/ccache-benchmark.yml")
    modes = ("vcpkg", "warm") if ccache_only else ("original", "cold", "warm")
    if ccache_only:
        print(f"\nConfiguration: {run.get('display_title', 'ccache comparison')}")
        if any(' (cold) /' in job['name'] for job in jobs) or 'cold=true' in run.get('display_title', ''):
            modes = ('cold', *modes)
            print("\n`cold` disables both compiler caching and vcpkg binary caching.")
        print("\n`vcpkg` and `warm` restore the same vcpkg binaries. Only `warm` restores compiler objects.")
    measured = {mode: {} for mode in modes}
    mode_pattern = "|".join(modes)
    details = []
    hardware = []
    images, compilers = set(), set()
    print("\n| Job | Result | " + " | ".join(FIELDS) + " |")
    print("|---|---|" + "---:|" * len(FIELDS))
    for job in sorted(jobs, key=lambda item: (not item["name"].startswith("Seed"), item["name"])):
        name = job["name"].split(" / ")[0]
        label = f"[{name}]({job['html_url']})"
        status = job["conclusion"] or job["status"]
        match = re.fullmatch(rf"Round ([123]) \(({mode_pattern})\)", name)
        values = ["—"] * len(FIELDS)
        log = ""
        if status == "success" and (match or (ccache_only and name.startswith("Seed"))):
            log = get_log(job["id"])
            if ccache_only and (cpu := runner_cpu(log)):
                hardware.append((label, *cpu))
        if match and status == "success":
            round_no, mode = match.groups()
            row = timings(job)
            measured[mode][round_no] = row
            values = list(map(duration, row))
            image, compiler, vcpkg, ccache = log_metadata(log)
            if image:
                images.update(image)
            if compiler:
                compilers.update(compiler)
            if mode != "original":
                ports = f"{vcpkg[0]} restored, {vcpkg[1]} built" if vcpkg else "see job log"
                hits = ", ccache: " + "/".join(ccache) + " hits" if ccache else ""
                details.append(f"- {label}: vcpkg: {ports}{hits}.")
        print(f"| {label} | {status} | " + " | ".join(values) + " |")
    if details:
        print("\n## Cache evidence\n\n" + "\n".join(details))
    if hardware:
        print("\n## Runner hardware\n\n| Job | CPU model | Native target probe | Target hash prefix | Build native |")
        print("|---|---|---|---|---|")
        for row in hardware:
            print("| " + " | ".join(str(value).replace("|", "\\|") for value in row) + " |")
    if images:
        print(f"\nRunner images: {', '.join(sorted(images))}.")
    if len(images) > 1 or len(compilers) > 1:
        print("\n**Caution:** Runner images or compiler checksums differed across trials.")
    if run["conclusion"] != "success" or not all(len(rows) == 3 for rows in measured.values()):
        print(f"\nNo final savings estimate: all {len(modes) * 3} measurements must pass.")
        return
    print("\n## Job runtime summary\n\n| Mode | Median | Range |\n|---|---:|---:|")
    medians = {}
    for mode, rows in measured.items():
        totals = [values[0] for values in rows.values()]
        medians[mode] = statistics.median(totals)
        print(f"| {mode} | {duration(medians[mode])} | {duration(min(totals))}–{duration(max(totals))} |")
    comparisons = [("vcpkg", "warm", "Net ccache savings")] if ccache_only else [
        ("original", "warm", "Net CI savings"), ("cold", "warm", "Savings from caches within the integration")
    ]
    if ccache_only and 'cold' in modes:
        comparisons.extend([('cold', 'vcpkg', 'vcpkg binary cache savings'),
                            ('cold', 'warm', 'Combined cache savings')])
    for mode, target, label in comparisons:
        delta = medians[mode] - medians[target]
        sign = "−" if delta < 0 else ""
        print(f"\n- **{label}:** {sign}{duration(abs(delta))} ({delta / medians[mode]:.1%}) relative to {mode}.")
    if ccache_only:
        paired = [measured["vcpkg"][i][0] - measured["warm"][i][0] for i in ("1", "2", "3")]
        print("\nPaired total runtime savings by round (positive means ccache was faster): "
              + ", ".join(f"{delta:+d}s" for delta in paired) + ".")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id", type=int)
    parser.add_argument("--repo", default="kislball/desbordante-cache-benchmark")
    args = parser.parse_args()
    endpoint = f"repos/{args.repo}/actions"
    run = json.loads(api(f"{endpoint}/runs/{args.run_id}"))
    jobs = json.loads(api(f"{endpoint}/runs/{args.run_id}/attempts/{run['run_attempt']}/jobs?per_page=100"))["jobs"]

    def get_log(job_id):
        try:
            return api("--allow-escape-sequences", f"{endpoint}/jobs/{job_id}/logs")
        except subprocess.CalledProcessError:
            print(f"Log unavailable for job {job_id}; see the job link", file=sys.stderr)
            return ""

    render(run, jobs, get_log)


if __name__ == "__main__":
    main()
