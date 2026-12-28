"""CLI and GUI entry point for KamuRadar."""

from __future__ import annotations

import argparse
import sys

from kamuradar import __version__
from kamuradar.analyzer.ollama_client import OllamaClient
from kamuradar.core.database import Database
from kamuradar.core.models import VERDICT_LABELS
from kamuradar.core.text_utils import is_ocr_available
from kamuradar.services.api_server import build_api_server
from kamuradar.services.exporter import export_jobs_to_csv, export_jobs_to_ics
from kamuradar.services.scanner import ScanService
from kamuradar.services.updater import apply_update, check_for_updates, get_installed_meta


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

    scan_p = sub.add_parser("scan", help="Aktif ilanları tara, analiz et ve bildirim/hatırlatıcı gönder")
    scan_p.add_argument("--no-notify", action="store_true", help="Bildirim gönderme")
    scan_p.add_argument("--reanalyze", action="store_true", help="Kayıtlı aktif ilanları yeniden analiz et")
    scan_p.add_argument("--limit", type=int, default=40, help="Analiz edilecek üst ilan limiti")

    list_p = sub.add_parser("list", help="Kayıtlı ilanları terminalde listele")
    list_p.add_argument("--eligible", action="store_true", help="Yalnızca başvurabileceğin (uygun) ilanlar")
    list_p.add_argument("--include-expired", action="store_true", help="Süresi geçen ilanları da göster")
    list_p.add_argument("--limit", type=int, default=25, help="Gösterilecek ilan sayısı")

    exp_p = sub.add_parser("export", help="Aktif ilanları .ics takvim veya .csv dosyasına aktar")
    exp_p.add_argument("--format", choices=["ics", "csv"], required=True, help="Çıktı formatı")
    exp_p.add_argument("--out", required=True, help="Hedef dosya yolu")
    exp_p.add_argument("--eligible", action="store_true", help="Yalnızca başvurabileceğin (uygun) ilanlar")
    exp_p.add_argument("--include-expired", action="store_true", help="Süresi geçen ilanları da ekle")

    srv_p = sub.add_parser("serve", help="Mobil uygulama entegrasyonu için yerel REST API sunucusunu başlat")
    srv_p.add_argument("--host", default=None, help="Dinlenecek adres (ör. 127.0.0.1 veya 0.0.0.0)")
    srv_p.add_argument("--port", type=int, default=None, help="Port numarası (varsayılan 8765)")
    srv_p.add_argument("--token", default=None, help="İsteğe bağlı Bearer token")

    upd_p = sub.add_parser("update", help="GitHub'dan yeni KamuRadar sürümünü kontrol et ve güncelle")
    upd_p.add_argument("--check", action="store_true", help="Yalnızca yeni sürüm olup olmadığını kontrol et")
    upd_p.add_argument("--force", action="store_true", help="Aynı sürüm olsa bile yeniden yükle")

    sub.add_parser("status", help="Veritabanı, Ollama ve OCR durumunu göster")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cmd = args.command or "gui"

    if cmd == "update":
        if args.check:
            info = check_for_updates()
            if info.error:
                print(f"[HATA] {info.error}")
                return 1
            cur_c = f" ({info.short_current_commit})" if info.short_current_commit else ""
            rem_c = f" ({info.short_remote_commit})" if info.short_remote_commit else ""
            print(f"Yüklü sürüm  : v{info.current_version}{cur_c}")
            print(f"GitHub sürüm : v{info.remote_version}{rem_c}")
            if info.commit_message:
                print(f"Son değişiklik: {info.commit_message}")
            if info.update_available:
                print("Durum        : YENİ GÜNCELLEME VAR — kurmak için `kamuradar update` çalıştırın.")
            else:
                print("Durum        : En güncel sürümü kullanıyorsunuz.")
            return 0

        res = apply_update(
            progress=lambda msg: print(f"[KamuRadar Güncelleme] {msg}", flush=True),
            force=args.force,
        )
        print(res.message)
        return 0 if res.ok else 1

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
            f"Toplam: {summary.total_fetched} aktif çekildi | {summary.total_new} yeni | "
            f"{summary.analyzed_count} analiz | {summary.eligible_count} uygun | "
            f"{summary.notified_count} bildirim | {summary.reminded_count} son gün hatırlatması | "
            f"{summary.followup_count} takip duyurusu"
        )
        return 0

    if cmd == "list":
        verdict = "uygun" if args.eligible else None
        items = db.list_jobs(
            verdict=verdict,
            active_only=not args.include_expired,
            limit=args.limit,
        )
        if not items:
            print("Aktif ilan bulunamadı. Önce `kamuradar scan` çalıştırın.")
            return 0
        for item in items:
            v = item.analysis.verdict if item.analysis else "bekliyor"
            label = VERDICT_LABELS.get(v, v)
            inst = f"{item.job.institution} — " if item.job.institution else ""
            dead = f" [Son: {item.job.deadline or item.job.deadline_iso}]" if (item.job.deadline or item.job.deadline_iso) else ""
            print(f"[{label:15s}] {inst}{item.job.title}{dead}")
            if item.analysis and v == "uygun_degil" and item.analysis.reasons_against:
                print(f"                  Elenme: {item.analysis.reasons_against[0]}")
            print(f"                  {item.job.url}")
        return 0

    if cmd == "export":
        verdict = "uygun" if args.eligible else None
        items = db.list_jobs(
            verdict=verdict,
            active_only=not args.include_expired,
            limit=500,
        )
        if args.format == "ics":
            n = export_jobs_to_ics(items, args.out)
            print(f"{n} ilan takvim dosyasına aktarıldı: {args.out}")
        else:
            n = export_jobs_to_csv(items, args.out)
            print(f"{n} ilan CSV dosyasına aktarıldı: {args.out}")
        return 0

    if cmd == "serve":
        from kamuradar.services.api_server import get_local_lan_ip

        server = build_api_server(db, host=args.host, port=args.port, token=args.token)
        addr, port = server.server_address
        disp_host = get_local_lan_ip() if addr in ("0.0.0.0", "::", "") else addr
        print(f"KamuRadar Mobil Web (PWA) : http://{disp_host}:{port}/", flush=True)
        print(f"KamuRadar REST API        : http://{disp_host}:{port}/api/health", flush=True)
        print("Durdurmak için Ctrl+C.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nSunucu kapatıldı.")
        finally:
            server.server_close()
        return 0

    if cmd == "status":
        meta = get_installed_meta()
        commit_tag = f" ({meta['commit'][:7]})" if meta.get("commit") else ""
        stats = db.get_stats(active_only=True)
        settings = db.get_settings()
        ok, msg, models = OllamaClient(settings.ollama_url).health_check()
        print(f"Sürüm      : v{__version__}{commit_tag}")
        print(f"Veritabanı : {db.db_path}")
        print(
            f"Aktif İlan : Toplam {stats['total']} | Başvurabilirsin {stats['uygun']} | "
            f"Metin Eksik {stats['kontrol_et']} | Uygun Değil {stats['uygun_degil']} | "
            f"Favori {stats['favori']} | Takip Uyarısı {stats.get('unseen_followups', 0)} "
            f"(Süresi geçmiş gizli: {stats['expired']})"
        )
        print(f"Ollama     : {'AKTİF' if ok else 'KAPALI'} — {msg}")
        print(f"Türkçe OCR : {'HAZIR (tesseract+poppler)' if is_ocr_available() else 'Opsiyonel (tesseract tesseract-data-tur poppler kurulu değil)'}")
        if models:
            print(f"Modeller   : {', '.join(models)}")
        return 0

    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
