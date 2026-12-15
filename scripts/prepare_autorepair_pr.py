import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import sys

ROOT = Path(__file__).resolve().parents[1]
PROPOSALS_DIR = ROOT / ".patches_autorepair"


def _allowed_target(value: str) -> Path:
    relative = PurePosixPath(value)
    if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
        raise ValueError("Ruta de destino inválida.")
    normalized = relative.as_posix()
    allowed = normalized == "main_auditor.py" or (
        normalized.endswith(".py") and (normalized.startswith("auditor/") or normalized.startswith("core/"))
    )
    if not allowed:
        raise ValueError("El destino no pertenece a los módulos Python autorizados.")
    target = (ROOT / normalized).resolve()
    if os.path.commonpath([str(ROOT.resolve()), str(target)]) != str(ROOT.resolve()):
        raise ValueError("La ruta de destino escapa del repositorio.")
    if not target.is_file():
        raise ValueError("El archivo objetivo no existe.")
    return target


def _set_output(name: str, value: str) -> None:
    output_file = os.environ.get("GITHUB_OUTPUT")
    if output_file:
        with open(output_file, "a", encoding="utf-8") as handle:
            handle.write(f"{name}={value}\\n")
    print(f"{name}={value}")


def main() -> int:
    if not PROPOSALS_DIR.exists():
        _set_output("changed", "false")
        return 0

    candidates = sorted(PROPOSALS_DIR.glob("*.json"), key=lambda item: item.name, reverse=True)
    if not candidates:
        _set_output("changed", "false")
        return 0

    proposal_path = candidates[0]
    proposal = json.loads(proposal_path.read_text(encoding="utf-8"))
    relative = str(proposal.get("archivo_objetivo") or "")
    target = _allowed_target(relative)
    current = target.read_text(encoding="utf-8")
    current_hash = hashlib.sha256(current.encode("utf-8")).hexdigest()

    if current_hash != proposal.get("base_sha256"):
        raise ValueError("El archivo cambió desde que se generó la propuesta; se rechaza el parche.")
    search = str(proposal.get("buscar_codigo") or "")
    replacement = str(proposal.get("reemplazar_codigo") or "")
    if not search or not replacement or current.count(search) != 1:
        raise ValueError("El bloque a reemplazar no coincide exactamente una sola vez.")
    updated = current.replace(search, replacement, 1)
    compile(updated, relative, "exec")
    proposed_hash = hashlib.sha256(updated.encode("utf-8")).hexdigest()
    if proposed_hash != proposal.get("proposed_sha256"):
        raise ValueError("El hash del código propuesto no coincide con el artefacto.")
    target.write_text(updated, encoding="utf-8")
    print(f"Parche preparado en workspace temporal: {relative}")
    _set_output("changed", "true")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"Propuesta rechazada: {type(error).__name__}: {error}", file=sys.stderr)
        raise SystemExit(1)
