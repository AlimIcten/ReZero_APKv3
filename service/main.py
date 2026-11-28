"""
EMT Translator - Komikku Tarzı Kısa Ömürlü Arka Plan Güncelleme Servisi
"""

import os
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
LIBS_DIR = ROOT_DIR / "libs"
for p in (ROOT_DIR, LIBS_DIR):
    if p.exists() and str(p) not in sys.path:
        sys.path.insert(0, str(p))

os.environ["KIVY_NO_ARGS"] = "1"

from src.android_notify import get_background_manager
from src.config import load_user_settings
from src.logger import get_logger
from src.update_checker import check_for_new_chapters, deliver_pending_notifications

logger = get_logger()


def run_ephemeral_check_service(*, services=None):
    bg_mgr = services.get_background_manager() if services is not None else get_background_manager()
    log = services.logger if services is not None else logger
    interval_hours = 0
    try:
        settings = services.load_user_settings() if services is not None else load_user_settings()
        try:
            interval_hours = int(settings.get("update_check_interval_hours", 0))
        except (TypeError, ValueError):
            interval_hours = 0
        if interval_hours <= 0:
            return
        bg_mgr.start_ephemeral_service_notification(
            title="EMT Translator",
            body="WCT ve Syosetu yeni bölümler kontrol ediliyor...",
        )
        result = services.check_for_new_chapters() if services is not None else check_for_new_chapters()
        if getattr(result, 'catalog_warnings', ()):
            log.info('[Arka Plan Servisi]: Tam fihrist doğrulanamadı; kontrol kısmi, kayıtlı liste korundu.')
        if result.has_new_wct or result.has_new_syosetu:
            delivered = services.deliver_pending_notifications() if services is not None else deliver_pending_notifications()
            if delivered:
                log.info(f"[Arka Plan Servisi]: Yeni bölüm bildirimi gönderildi -> {result.notification_title}")
            else:
                log.info('[Arka Plan Servisi]: Yayın bildirimi bekliyor; gönderim/izin engeli var.')
        else:
            log.debug("[Arka Plan Servisi]: Yeni bölüm yok, sessizce kapanıyor.")
    except Exception as exc:
        log.debug(f"[Arka Plan Servisi Hatası]: {exc}")
    finally:
        try:
            if interval_hours > 0 and not bg_mgr.is_scheduled_update_check():
                # JobScheduler repeats independently, even after process death.
                # A legacy/manual p4a start still refreshes the schedule.
                latest = services.load_user_settings() if services is not None else load_user_settings()
                bg_mgr.schedule_update_check_alarm(int(latest.get("update_check_interval_hours", 0)))
        finally:
            bg_mgr.stop_ephemeral_service()


def main():
    from src.session import AppSession
    try:
        with AppSession.from_platform() as services:
            run_ephemeral_check_service(services=services)
    except Exception:
        # Storage/context failure must still stop the Java service. No settings
        # or API operation is retried through this legacy cleanup adapter.
        get_background_manager().stop_ephemeral_service()


if __name__ == "__main__":
    main()
