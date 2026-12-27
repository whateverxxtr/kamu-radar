"""CLI and GUI entry point for KamuRadar."""

from __future__ import annotations

import argparse
import sys

from kamuradar import __version__
from kamuradar.analyzer.ollama_client import OllamaClient
from kamuradar.core.database import Database
from kamuradar.core.models import VERDICT_LABELS
from kamuradar.services.scanner import ScanService


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kamuradar",
        description="KamuRadar — Türkiye Kamu İlanları Takip ve Ollama Uygunluk Analiz Uygulaması",
    )
    parser.add_argument("--version", action="version", version=f"kamuradar {__version__}")
    parser.add_argument("--db", default=None, help="Özel SQLite veritabanı yolu")

    sub = parser.add_subparsers(dest="command")

    gui_p = sub.add_parser("gui", help="Linux masaüstü arayüzünü aç (varsayılan)")
    gui_p.add_argument(
        "--minimized",
        action="store_true",
        help="Uygulamayı sistem tepsisinde gizli başlat",
    )

    scan_p = sub.add_parser("scan", help="İlanları arka planda tara, analiz et ve bildirim gönder")
    scan_p.add_argument("--no-notify", action="store_true", help="Masaüstü bildirimi gönderme")
    scan_p.add_argument("--reanalyze", action="store_true", help="Kayıtlı ilanları da yeniden analiz et")
    scan_p.add_argument("--limit", type=int, default=40, help="Analiz edilecek üst ilan limiti")

    list_p = sub.add_parser("list", help="Kayıtlı ilanları terminalde listele")
    list_p.add_argument("--eligible", action="store_true", help="Yalnızca uygun ve kısmen uygun ilanlar")
    list_p.add_argument("--limit", type=int, default=25, help="Gösterilecek ilan sayısı")

    sub.add_parser("status", help="Veritabanı ve Ollama durumunu göster")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cmd = args.command or "gui"

    if cmd == "gui":
        from kamuradar.gui.main_window import run_gui

        return run_gui(db_path=args.db, start_minimized=getattr(args, "minimized", False))

    db = Database(args.db)

    if cmd == "scan":
        service = ScanService(db)
        summary = service.run_scan(
            progress=lambda msg: print(f"[KamuRadar] {msg}", flush=True),
            notify=not args.no_notify,
            analyze_limit=args.limit,
            reanalyze_all=args.reanalyze,
        )
        print("\n=== TARAMA ÖZETİ ===")
        for sr in summary.source_results:
            state = f"OK ({sr.fetched_count} ilan, {sr.new_count} yeni)" if sr.ok else f"HATA: {sr.error}"
            print(f" - {sr.source_name}: {state}")
        print(
            f"Toplam: {summary.total_fetched} çekildi | {summary.total_new} yeni | "
            f"{summary.analyzed_count} analiz | {summary.eligible_count} uygun | "
            f"{summary.notified_count} bildirim"
        )
        return 0

    if cmd == "list":
        verdict = "uygun_ve_kismen" if args.eligible else None
        items = db.list_jobs(verdict=verdict, limit=args.limit)
        if not items:
            print("Kayıtlı ilan bulunamadı. Önce `kamuradar scan` çalıştırın.")
            return 0
        for item in items:
            v = item.analysis.verdict if item.analysis else "bekliyor"
            sc = item.analysis.score if item.analysis else 0
            label = VERDICT_LABELS.get(v, v)
            inst = f"{item.job.institution} — " if item.job.institution else ""
            print(f"[{label:12s} %{sc:3d}] {inst}{item.job.title}")
            print(f"               {item.job.url}")
        return 0

    if cmd == "status":
        stats = db.get_stats()
        settings = db.get_settings()
        ok, msg, models = OllamaClient(settings.ollama_url).health_check()
        print(f"Veritabanı : {db.db_path}")
        print(
            f"İlanlar    : Toplam {stats['total']} | Uygun {stats['uygun']} | "
            f"Kısmen {stats['kismen_uygun']} | Favori {stats['favori']} | Başvuruldu {stats['basvuruldu']}"
        )
        print(f"Ollama     : {'AKTİF' if ok else 'KAPALI'} — {msg}")
        if models:
            print(f"Modeller   : {', '.join(models)}")
        return 0

    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
