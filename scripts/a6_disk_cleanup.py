#!/usr/bin/env python3
"""Limpa uploads de runs encerrados. Dry-run é o padrão.

Só entra /var/tmp/odisseu-a6-incoming/gha-<id>. Volume, sessão, backup,
diário, imagem e cache ficam fora. Aplicar exige --apply e o mesmo lock
da janela. Sob o lock, a janela precisa estar encerrada e o upload não
pode aparecer no diário nem numa retomada.
"""

from __future__ import annotations

import json
import os
import re
import stat
import sys
from pathlib import Path

from a6_production_deploy import DeployError
from a6_window_journal import JOURNAL, WindowLock


INCOMING = Path("/var/tmp/odisseu-a6-incoming")
STATE = Path("/home/caioclavico/.odisseu-a6-window")
WINDOW = re.compile(r"^gha-[0-9]{1,20}$")
ALLOWED = {"node.json", "node.tar.gz", "jvm.json", "jvm.tar.gz"}
MOTIVO = {
    "abandoned_run_upload": "run abandonado, sem janela aberta nem retomada",
    "finished_run_upload": "janela encerrada e upload fora do diário e da retomada",
    "window_incomplete": "janela incompleta",
    "upload_referenced": "upload referenciado pelo diário",
    "resume_referenced": "upload necessário para retomada",
    "symlink_refused": "symlink recusado",
    "upload_path_invalid": "caminho fora do diretório autorizado",
    "upload_contents_unexpected": "conteúdo do upload não é o par de imagens",
    "checkpoint_indeterminate": "diário ilegível",
}


def _records(state):
    state = Path(state)
    found = []
    names = []
    current = state / JOURNAL
    if current.exists() or current.is_symlink():
        names.append(current)
    if state.is_dir():
        names.extend(sorted(path for path in state.glob("a6-window-*.done.json")))
    for path in names:
        if path.is_symlink() or not path.is_file():
            raise DeployError("checkpoint_indeterminate")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise DeployError("checkpoint_indeterminate") from exc
        if not isinstance(data, dict):
            raise DeployError("checkpoint_indeterminate")
        found.append(data)
    return found


def _reason(records, window_id, upload):
    text = str(upload)
    matched = False
    for record in records:
        if text in json.dumps(record, ensure_ascii=False):
            return "upload_referenced"
        if record.get("windowId") != window_id:
            continue
        matched = True
        if record.get("deployComplete") is not True:
            return "window_incomplete"
        if record.get("pending") is not None or record.get("next"):
            return "resume_referenced"
    if matched:
        return "finished_run_upload"
    return "abandoned_run_upload"


def _measure(directory):
    info = directory.lstat()
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise DeployError("upload_path_invalid")
    total = info.st_size
    for child in directory.iterdir():
        child_info = child.lstat()
        if stat.S_ISLNK(child_info.st_mode):
            raise DeployError("symlink_refused")
        if not stat.S_ISREG(child_info.st_mode) or child.name not in ALLOWED:
            raise DeployError("upload_contents_unexpected" if stat.S_ISREG(child_info.st_mode)
                              else "upload_path_invalid")
        total += child_info.st_size
    return total


def _contained(root, path):
    root = Path(root)
    path = Path(path)
    if path.is_symlink() or root.is_symlink():
        raise DeployError("symlink_refused")
    try:
        resolved_root = root.resolve()
        resolved = path.resolve()
        resolved.relative_to(resolved_root)
    except (OSError, ValueError) as exc:
        raise DeployError("upload_path_invalid") from exc
    if resolved.parent != resolved_root or not WINDOW.fullmatch(path.name):
        raise DeployError("upload_path_invalid")
    return resolved


def inspect_uploads(incoming, state, window=None):
    """Lista o que seria descartado. Não apaga e não pega o lock."""
    incoming = Path(incoming)
    if window is not None and not WINDOW.fullmatch(str(window)):
        raise DeployError("upload_path_invalid")
    if incoming.is_symlink() or not incoming.is_dir():
        raise DeployError("upload_path_invalid")
    records = _records(state)
    eligible = []
    refused = []
    if window:
        chosen = incoming / window
        children = [chosen] if chosen.exists() or chosen.is_symlink() else []
    else:
        children = sorted(incoming.iterdir())
    for path in children:
        item = {"path": str(path), "windowId": path.name, "bytes": 0, "eligible": False}
        try:
            resolved = _contained(incoming, path)
            if not resolved.is_dir():
                raise DeployError("upload_path_invalid")
            reason = _reason(records, path.name, resolved)
            item["reason"] = reason
            item["motivo"] = MOTIVO[reason]
            if reason in ("finished_run_upload", "abandoned_run_upload"):
                item["bytes"] = _measure(resolved)
                item["eligible"] = True
                eligible.append(item)
            else:
                refused.append(item)
        except DeployError as exc:
            item["reason"] = str(exc)
            item["motivo"] = MOTIVO.get(str(exc), str(exc))
            refused.append(item)
    return {
        "action": "dry-run",
        "incoming": str(incoming),
        "eligible": eligible,
        "refused": refused,
        "reclaimableBytes": sum(item["bytes"] for item in eligible),
        "deleted": [],
    }


def _delete(directory):
    resolved = directory
    files = []
    for child in resolved.iterdir():
        info = child.lstat()
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode) or child.name not in ALLOWED:
            raise DeployError("symlink_refused" if stat.S_ISLNK(info.st_mode) else "upload_path_invalid")
        files.append(child)
    for child in files:
        os.unlink(child)
    os.rmdir(resolved)


def apply_uploads(incoming, state, window=None):
    """Apaga só o que continua elegível com o lock da janela na mão."""
    state = Path(state)
    with WindowLock(state):
        report = inspect_uploads(incoming, state, window)
        deleted = []
        for item in report["eligible"]:
            confirmed = inspect_uploads(incoming, state, item["windowId"])
            current = next((row for row in confirmed["eligible"] if row["path"] == item["path"]), None)
            if current is None:
                report["refused"].append(dict(item, eligible=False, bytes=0, reason="upload_referenced"))
                continue
            _delete(Path(item["path"]))
            deleted.append(current)
        report["deleted"] = deleted
        report["action"] = "apply"
        report["eligible"] = [item for item in report["eligible"] if item["path"] not in {row["path"] for row in deleted}]
        report["reclaimableBytes"] = sum(item["bytes"] for item in deleted)
        return report


def _emit(report):
    text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    if "GH_TOKEN" in text or "GITHUB_TOKEN" in text:
        raise DeployError("secret_in_output")
    print(text)


def workflow_cleanup():
    """Envia este arquivo e aplica só a janela do run, no mesmo critério."""
    import shlex
    import subprocess

    from a6_production_contract import VM

    window = os.environ.get("A6_WINDOW_ID", "")
    if not WINDOW.fullmatch(window):
        raise DeployError("upload_path_invalid")
    remote = "/tmp/a6-disk-cleanup.py"
    target = VM["instance"] + ":" + remote
    copied = subprocess.run([
        "gcloud", "compute", "scp", "--project=" + VM["project"], "--zone=" + VM["zone"], "--quiet",
        str(Path(__file__).resolve()), target,
    ], check=False)
    if copied.returncode != 0:
        return copied.returncode
    command = " ".join([
        "PYTHONPATH=/usr/local/lib/odisseu-a6/current",
        "python3", remote, "--apply", "--window", shlex.quote(window),
        "--incoming", shlex.quote(str(INCOMING)),
        "--state", shlex.quote(str(STATE)),
    ])
    completed = subprocess.run([
        "gcloud", "compute", "ssh", VM["instance"],
        "--project=" + VM["project"], "--zone=" + VM["zone"], "--quiet",
        "--command=" + command,
    ], check=False)
    return completed.returncode


def main(argv):
    import argparse

    parser = argparse.ArgumentParser(description="Limpa uploads de runs encerrados")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--workflow", action="store_true")
    parser.add_argument("--window")
    parser.add_argument("--incoming", default=str(INCOMING))
    parser.add_argument("--state", default=str(STATE))
    args = parser.parse_args(argv)
    try:
        if args.workflow:
            return workflow_cleanup()
        report = apply_uploads(args.incoming, args.state, args.window) if args.apply else inspect_uploads(
            args.incoming, args.state, args.window)
    except DeployError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    _emit(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
