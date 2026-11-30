"""
EMT Translator - Android Arka Plan Kilidi (WakeLock/WifiLock), Bildirim ve EPUB Açıcı Yöneticisi
Çeviri sırasında ekran kapansa veya uygulama arka plana atılsa bile işlemciyi ve
ağ bağlantısını uyanık tutar; bildirim çubuğunda canlı Progress Bar gösterir,
pil izni durumunu sorgular ve tamamlanan EPUB dosyalarını harici okuyucuyla açar.
Masaüstü (Linux) ortamında hata vermeden uyumlu çalışır.
"""

import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Optional, Tuple

try:
    from kivy.utils import platform
except ImportError:
    platform = "android" if "ANDROID_ARGUMENT" in os.environ else "linux"

from .logger import get_logger

logger = get_logger()


class AndroidBackgroundManager:
    """Android WakeLock, WifiLock, Canlı Bildirim ve Intent yöneticisi."""

    CHANNEL_PROGRESS_ID = "emt_translation_progress"
    CHANNEL_ALERT_ID = "emt_translation_alert"
    NOTIF_ID_PROGRESS = 1001
    NOTIF_ID_COMPLETE = 1002

    def __init__(self, *, log=None):
        self.logger = logger if log is None else log
        self.is_android = (platform == "android")
        self._wake_lock = None
        self._wifi_lock = None
        self._notif_manager = None
        self._context = None
        self._pending_intent = None
        self._icon_id: int = 0
        self._channels_initialized = False
        self._last_notif_ts: float = 0.0

    def _build_launch_pending_intent(self, sdk_int: int):
        if self._context is None:
            return None
        try:
            from jnius import autoclass
            Intent = autoclass("android.content.Intent")
            PendingIntent = autoclass("android.app.PendingIntent")
            intent = None
            try:
                pm = self._context.getPackageManager()
                if pm is not None:
                    intent = pm.getLaunchIntentForPackage(self._context.getPackageName())
            except Exception:
                intent = None
            if intent is None:
                PythonActivity = autoclass("org.kivy.android.PythonActivity")
                intent = Intent(self._context, PythonActivity)
                intent.setAction(Intent.ACTION_MAIN)
                intent.addCategory(Intent.CATEGORY_LAUNCHER)
            intent.addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP)
            pi_flags = PendingIntent.FLAG_UPDATE_CURRENT
            if sdk_int >= 23:
                pi_flags |= 67108864  # PendingIntent.FLAG_IMMUTABLE
            return PendingIntent.getActivity(self._context, 0, intent, pi_flags)
        except Exception as exc:
            self.logger.debug(f"PendingIntent oluşturulamadı: {exc}")
            return None

    def _init_android_handles(self) -> bool:
        """PyJNIus üzerinden Android Context ve NotificationManager nesnelerini hazırlar."""
        if not self.is_android:
            return False
        if self._context is not None and self._notif_manager is not None:
            return True

        try:
            from jnius import autoclass, cast

            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            Context = autoclass("android.content.Context")
            Intent = autoclass("android.content.Intent")
            PendingIntent = autoclass("android.app.PendingIntent")
            BuildVersion = autoclass("android.os.Build$VERSION")

            activity = PythonActivity.mActivity
            if activity is None:
                return False

            self._context = activity.getApplicationContext()
            self._notif_manager = cast(
                "android.app.NotificationManager",
                self._context.getSystemService(Context.NOTIFICATION_SERVICE),
            )

            app_info = self._context.getApplicationInfo()
            self._icon_id = int(app_info.icon) if app_info and app_info.icon else 17301659

            sdk_int = int(BuildVersion.SDK_INT)
            self._pending_intent = self._build_launch_pending_intent(sdk_int)

            self._ensure_channels(sdk_int)
            return True
        except Exception as exc:
            self.logger.debug(f"Android bildirim servisi başlatılamadı: {exc}")
            return False

    def _ensure_channels(self, sdk_int: int):
        """Android 8.0+ (API 26+) için bildirim kanallarını oluşturur."""
        if self._channels_initialized or sdk_int < 26 or self._notif_manager is None:
            return
        try:
            from jnius import autoclass

            NotificationChannel = autoclass("android.app.NotificationChannel")
            NotificationManager = autoclass("android.app.NotificationManager")
            JavaString = autoclass("java.lang.String")

            prog_ch = NotificationChannel(
                JavaString(self.CHANNEL_PROGRESS_ID),
                JavaString("Çeviri İlerlemesi"),
                NotificationManager.IMPORTANCE_LOW,
            )
            prog_ch.setDescription(JavaString("Arka planda devam eden çeviri ilerleme durumu"))
            prog_ch.enableVibration(False)
            prog_ch.setSound(None, None)
            self._notif_manager.createNotificationChannel(prog_ch)

            alert_ch = NotificationChannel(
                JavaString(self.CHANNEL_ALERT_ID),
                JavaString("Çeviri Tamamlandı Bildirimleri"),
                NotificationManager.IMPORTANCE_DEFAULT,
            )
            alert_ch.setDescription(JavaString("Bölüm çevirisi tamamlandığında veya hata oluştuğunda bildirir"))
            self._notif_manager.createNotificationChannel(alert_ch)

            self._channels_initialized = True
        except Exception as exc:
            self.logger.debug(f"Bildirim kanalı oluşturulamadı: {exc}")

    def is_battery_optimization_ignored(self) -> bool:
        if not self.is_android:
            return True
        if not self._init_android_handles():
            return False
        try:
            from jnius import autoclass, cast

            Context = autoclass("android.content.Context")
            pm = cast("android.os.PowerManager", self._context.getSystemService(Context.POWER_SERVICE))
            pkg_name = self._context.getPackageName()
            if pm and pkg_name:
                return bool(pm.isIgnoringBatteryOptimizations(pkg_name))
        except Exception as exc:
            self.logger.debug(f"Pil optimizasyonu durumu okunamadı: {exc}")
        return False

    def request_battery_optimization_exemption(self) -> bool:
        if not self._init_android_handles():
            return False
        try:
            from jnius import autoclass, cast

            Context = autoclass("android.content.Context")
            Settings = autoclass("android.provider.Settings")
            Intent = autoclass("android.content.Intent")
            Uri = autoclass("android.net.Uri")
            PythonActivity = autoclass("org.kivy.android.PythonActivity")

            pm = cast("android.os.PowerManager", self._context.getSystemService(Context.POWER_SERVICE))
            pkg_name = self._context.getPackageName()

            if pm and not pm.isIgnoringBatteryOptimizations(pkg_name):
                intent = Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS)
                intent.setData(Uri.parse(f"package:{pkg_name}"))
                PythonActivity.mActivity.startActivity(intent)
                return True
            return True
        except Exception as exc:
            self.logger.debug(f"Pil optimizasyonu istisnası istenemedi: {exc}")
            return False

    def open_epub_file(self, local_epub_path: str) -> Tuple[bool, str]:
        path_obj = Path(local_epub_path)
        file_name = path_obj.name

        if not self.is_android:
            if not path_obj.exists():
                return False, f"EPUB dosyası bulunamadı: {file_name}"
            try:
                clean_env = {k: v for k, v in os.environ.items() if k != "GEMINI_API_KEYS"}
                subprocess.Popen(["xdg-open", str(path_obj)], env=clean_env)
                return True, f"Açılıyor: {file_name}"
            except Exception as exc:
                return False, f"Masaüstü okuyucu başlatılamadı: {exc}"

        if not self._init_android_handles():
            return False, "Android servisi hazır değil."

        try:
            from jnius import autoclass

            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            BuildVersion = autoclass("android.os.Build$VERSION")
            Intent = autoclass("android.content.Intent")
            Uri = autoclass("android.net.Uri")
            JavaString = autoclass("java.lang.String")

            sdk_int = int(BuildVersion.SDK_INT)
            target_uri = None

            if sdk_int >= 29:
                MediaStoreDownloads = autoclass("android.provider.MediaStore$Downloads")
                MediaColumns = autoclass("android.provider.MediaStore$MediaColumns")
                ContentUris = autoclass("android.content.ContentUris")

                resolver = self._context.getContentResolver()
                collection = MediaStoreDownloads.EXTERNAL_CONTENT_URI
                projection = [MediaColumns._ID]
                selection = f"{MediaColumns.DISPLAY_NAME}=? AND {MediaColumns.RELATIVE_PATH} LIKE ?"
                selection_args = [file_name, "Download/EMT_Translator%"]
                cursor = resolver.query(collection, projection, selection, selection_args, None)
                if cursor is not None:
                    try:
                        if cursor.moveToFirst():
                            item_id = cursor.getLong(0)
                            target_uri = ContentUris.withAppendedId(collection, item_id)
                    finally:
                        cursor.close()

                if target_uri is None and path_obj.exists():
                    from .pipeline import _export_epub_to_android
                    _export_epub_to_android(str(path_obj))
                    cursor = resolver.query(collection, projection, selection, selection_args, None)
                    if cursor is not None:
                        try:
                            if cursor.moveToFirst():
                                item_id = cursor.getLong(0)
                                target_uri = ContentUris.withAppendedId(collection, item_id)
                        finally:
                            cursor.close()
            else:
                Environment = autoclass("android.os.Environment")
                pub_dir = Path(
                    Environment.getExternalStoragePublicDirectory(
                        Environment.DIRECTORY_DOWNLOADS
                    ).getAbsolutePath()
                ) / "EMT_Translator" / file_name
                root_key = None
                if pub_dir.exists():
                    root_key = "downloads"
                elif path_obj.exists():
                    root_key = "output"
                if root_key is not None:
                    from urllib.parse import quote
                    pkg = self._context.getPackageName()
                    target_uri = Uri.parse(f"content://{pkg}.epubprovider/{root_key}/{quote(file_name)}")

            if target_uri is None:
                return False, f"'{file_name}' bulunamadı. Lütfen bölümü yeniden derleyin."

            view_intent = Intent(Intent.ACTION_VIEW)
            view_intent.setDataAndType(target_uri, JavaString("application/epub+zip"))
            view_intent.addFlags(1 | 268435456)

            # Doğrudan ACTION_VIEW başlat: Android'in kendi ResolverActivity'si
            # 'Sadece bir kez / Her zaman' (varsayılan uygulama) seçeneğini sunar.
            PythonActivity.mActivity.startActivity(view_intent)
            return True, f"E-Kitap okuyucu açılıyor: {file_name}"
        except Exception as exc:
            self.logger.warning(f"EPUB açılamadı ({file_name}): {exc}")
            return False, f"EPUB okuyucu bulunamadı veya açılamadı ({exc})"

    def save_image_to_downloads(self, source_path: str, file_name: str = "") -> tuple:
        """İllüstrasyonu Android Downloads/EMT_Translator/Illustrations veya masaüstü Downloads klasörüne kaydeder."""
        src = Path(source_path)
        if not src.exists():
            return False, "Görsel henüz indirilmedi."
        clean_name = re.sub(r"[^A-Za-z0-9._-]+", "_", (file_name or src.name).strip()).strip("._") or src.name
        if not Path(clean_name).suffix:
            clean_name += src.suffix or ".png"
        mime = "image/jpeg" if clean_name.lower().endswith((".jpg", ".jpeg")) else "image/png"

        if not self.is_android:
            try:
                out_dir = Path.home() / "Downloads" / "EMT_Translator" / "Illustrations"
                out_dir.mkdir(parents=True, exist_ok=True)
                dest = out_dir / clean_name
                shutil.copy2(src, dest)
                return True, f"Görsel kaydedildi: {dest.name}"
            except Exception as exc:
                return False, f"Görsel kaydedilemedi: {exc}"

        if not self._init_android_handles():
            return False, "Android bağlamı hazır değil."
        try:
            from jnius import autoclass
            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            Build = autoclass("android.os.Build$VERSION")
            Environment = autoclass("android.os.Environment")
            context = PythonActivity.mActivity
            if int(Build.SDK_INT) >= 29:
                MediaColumns = autoclass("android.provider.MediaStore$MediaColumns")
                ContentValues = autoclass("android.content.ContentValues")
                MediaStoreImages = autoclass("android.provider.MediaStore$Images$Media")
                JavaString = autoclass("java.lang.String")
                resolver = context.getContentResolver()
                values = ContentValues()
                values.put(MediaColumns.DISPLAY_NAME, JavaString(clean_name))
                values.put(MediaColumns.MIME_TYPE, JavaString(mime))
                values.put(MediaColumns.RELATIVE_PATH, JavaString(Environment.DIRECTORY_PICTURES + "/EMT_Translator"))
                uri = resolver.insert(MediaStoreImages.EXTERNAL_CONTENT_URI, values)
                if uri is None:
                    return False, "Galeri kaydı oluşturulamadı."
                stream = resolver.openOutputStream(uri)
                try:
                    data = src.read_bytes()
                    stream.write(data)
                    stream.flush()
                finally:
                    stream.close()
                return True, f"Galeriye kaydedildi: Pictures/EMT_Translator/{clean_name}"
            out_dir = Path(
                Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_PICTURES).getAbsolutePath()
            ) / "EMT_Translator"
            out_dir.mkdir(parents=True, exist_ok=True)
            dest = out_dir / clean_name
            shutil.copy2(src, dest)
            return True, f"Galeriye kaydedildi: {clean_name}"
        except Exception as exc:
            self.logger.warning(f"Görsel kaydedilemedi ({clean_name}): {exc}")
            return False, f"Görsel kaydedilemedi ({exc})"

    def _stage_share_file(
        self,
        cache_dir: Path,
        path_obj: Path,
        display_name: str = "",
        mime_type: str = "",
    ) -> Path:
        """Paylaşılacak dosyayı önbellekteki emt-share dizinine güvenli bir adla kopyalar."""
        allowed_exts = {".epub", ".jpg", ".jpeg", ".png"}
        mime_ext_map = {
            "application/epub+zip": ".epub",
            "image/jpeg": ".jpg",
            "image/png": ".png",
        }
        src_ext = path_obj.suffix.lower()
        target_ext = src_ext if src_ext in allowed_exts else mime_ext_map.get(mime_type, ".epub")

        raw_name = (display_name or path_obj.name).strip()
        clean_name = re.sub(r"[^A-Za-z0-9._-]+", "_", raw_name)
        clean_name = re.sub(r"\.{2,}", ".", clean_name).strip("._") or "share"
        ext = Path(clean_name).suffix.lower()
        expected_exts = {".jpg", ".jpeg"} if target_ext in {".jpg", ".jpeg"} else {target_ext}
        if ext not in allowed_exts or ext not in expected_exts:
            stem = Path(clean_name).stem if ext else clean_name
            stem = re.sub(r"\.{2,}", ".", stem).strip("._") or "share"
            clean_name = f"{stem}{target_ext}"

        share_dir = Path(cache_dir) / "emt-share"
        share_dir.mkdir(parents=True, exist_ok=True)
        now = time.time()
        existing = []
        for entry in share_dir.iterdir():
            if entry.is_file() and not entry.name.startswith("."):
                try:
                    st = entry.stat()
                    if now - st.st_mtime > 3600:
                        entry.unlink()
                    else:
                        existing.append((st.st_mtime, entry))
                except OSError:
                    pass
        if len(existing) > 8:
            existing.sort(key=lambda item: item[0], reverse=True)
            for _mtime, old_entry in existing[8:]:
                if old_entry.name != clean_name:
                    try:
                        old_entry.unlink()
                    except OSError:
                        pass

        target = share_dir / clean_name
        tmp = share_dir / f".{os.getpid()}.{threading.get_ident()}.{clean_name}.tmp"
        try:
            shutil.copyfile(path_obj, tmp)
            os.replace(tmp, target)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
        return target

    def share_file(
        self,
        file_path: str,
        *,
        mime_type: str = "application/epub+zip",
        title: str = "Paylaş",
        display_name: str = "",
    ) -> tuple:
        """EPUB veya görseli Android ACTION_SEND paylaşım penceresiyle paylaşır."""
        path_obj = Path(file_path)
        if not path_obj.exists():
            return False, f"Dosya bulunamadı: {path_obj.name}"
        if not self.is_android:
            return True, f"Paylaşım dosyası hazır: {path_obj}"
        if not self._init_android_handles():
            return False, "Android bağlamı hazır değil."
        try:
            from urllib.parse import quote
            from jnius import autoclass, cast

            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            Intent = autoclass("android.content.Intent")
            Uri = autoclass("android.net.Uri")
            ClipData = autoclass("android.content.ClipData")
            JavaString = autoclass("java.lang.String")

            activity = getattr(PythonActivity, "mActivity", None)
            ctx = activity or self._context
            pkg = ctx.getPackageName()
            files_dir = Path(ctx.getFilesDir().getAbsolutePath())
            output_dir = files_dir / "emt-data" / "output"
            try:
                in_private_output = path_obj.resolve().parent == output_dir.resolve()
            except OSError:
                in_private_output = False

            if (
                mime_type == "application/epub+zip"
                and (not display_name or display_name == path_obj.name)
                and path_obj.suffix.lower() == ".epub"
                and ".." not in path_obj.name
                and in_private_output
            ):
                label_name = path_obj.name
                target_uri = Uri.parse(f"content://{pkg}.epubprovider/output/{quote(label_name)}")
            else:
                cache_dir = Path(ctx.getCacheDir().getAbsolutePath())
                staged = self._stage_share_file(
                    cache_dir,
                    path_obj,
                    display_name=display_name,
                    mime_type=mime_type,
                )
                label_name = staged.name
                target_uri = Uri.parse(f"content://{pkg}.epubprovider/share/{quote(label_name)}")

            if target_uri is None:
                return False, f"Paylaşım URI'si oluşturulamadı: {path_obj.name}"

            grant_flag = getattr(Intent, "FLAG_GRANT_READ_URI_PERMISSION", 1)
            send_intent = Intent(Intent.ACTION_SEND)
            send_intent.setType(JavaString(mime_type))
            send_intent.putExtra(Intent.EXTRA_STREAM, cast("android.os.Parcelable", target_uri))
            send_intent.setClipData(
                ClipData.newRawUri(cast("java.lang.CharSequence", JavaString(label_name)), target_uri)
            )
            send_intent.addFlags(grant_flag)
            chooser = Intent.createChooser(
                send_intent,
                cast("java.lang.CharSequence", JavaString(title)),
            )
            chooser.addFlags(grant_flag)
            if activity is not None:
                activity.startActivity(chooser)
            else:
                chooser.addFlags(getattr(Intent, "FLAG_ACTIVITY_NEW_TASK", 268435456))
                ctx.startActivity(chooser)
            return True, f"Paylaşım açılıyor: {label_name}"
        except Exception as exc:
            self.logger.warning(f"Dosya paylaşılamadı ({path_obj.name}): {exc}")
            return False, f"Paylaşılamadı ({exc})"

    def get_update_cache_dir(self, fallback_root: Optional[Path] = None) -> Path:
        """Güncelleme APK'larının indirileceği önbellek dizinini döndürür."""
        if self.is_android and self._init_android_handles():
            try:
                from jnius import autoclass

                PythonActivity = autoclass("org.kivy.android.PythonActivity")
                ctx = getattr(PythonActivity, "mActivity", None) or self._context
                if ctx is not None:
                    cache_dir = Path(ctx.getCacheDir().getAbsolutePath()) / "emt-updates"
                    cache_dir.mkdir(parents=True, exist_ok=True)
                    return cache_dir
            except Exception:
                pass
        base = Path(fallback_root) if fallback_root is not None else Path.cwd()
        target = base / ".updates"
        target.mkdir(parents=True, exist_ok=True)
        return target

    def open_url(self, url: str) -> Tuple[bool, str]:
        """Güvenli HTTPS bağlantısını tarayıcıda açar."""
        clean = str(url or "").strip()
        if not clean.startswith("https://"):
            return False, "Yalnızca HTTPS bağlantıları açılabilir."
        if not self.is_android:
            try:
                import webbrowser
                webbrowser.open(clean)
                return True, "Tarayıcıda açılıyor…"
            except Exception as exc:
                return False, f"Tarayıcı açılamadı ({exc})"
        if not self._init_android_handles():
            return False, "Android bağlamı hazır değil."
        try:
            from jnius import autoclass

            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            Intent = autoclass("android.content.Intent")
            Uri = autoclass("android.net.Uri")

            activity = getattr(PythonActivity, "mActivity", None)
            ctx = activity or self._context
            intent = Intent(Intent.ACTION_VIEW, Uri.parse(clean))
            if activity is not None:
                activity.startActivity(intent)
            else:
                intent.addFlags(getattr(Intent, "FLAG_ACTIVITY_NEW_TASK", 268435456))
                ctx.startActivity(intent)
            return True, "Tarayıcıda açılıyor…"
        except Exception as exc:
            self.logger.warning(f"Bağlantı açılamadı: {exc}")
            return False, f"Bağlantı açılamadı ({exc})"

    def install_apk_file(self, apk_path: str) -> Tuple[bool, str]:
        """İndirilen APK dosyasını Android paket yükleyicisiyle açar."""
        path_obj = Path(apk_path)
        if not path_obj.exists() or path_obj.suffix.lower() != ".apk":
            return False, f"Geçerli APK dosyası bulunamadı: {path_obj.name}"
        if not self.is_android:
            return True, f"APK hazır: {path_obj}"
        if not self._init_android_handles():
            return False, "Android bağlamı hazır değil."
        try:
            from urllib.parse import quote
            from jnius import autoclass

            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            Intent = autoclass("android.content.Intent")
            Uri = autoclass("android.net.Uri")
            BuildVersion = autoclass("android.os.Build$VERSION")
            JavaString = autoclass("java.lang.String")

            activity = getattr(PythonActivity, "mActivity", None)
            ctx = activity or self._context
            pkg = ctx.getPackageName()

            sdk_int = int(getattr(BuildVersion, "SDK_INT", 26))
            if sdk_int >= 26:
                pm = ctx.getPackageManager()
                if pm is not None and hasattr(pm, "canRequestPackageInstalls") and not pm.canRequestPackageInstalls():
                    Settings = autoclass("android.provider.Settings")
                    perm_intent = Intent(
                        Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                        Uri.parse(f"package:{pkg}"),
                    )
                    if activity is not None:
                        activity.startActivity(perm_intent)
                    else:
                        perm_intent.addFlags(getattr(Intent, "FLAG_ACTIVITY_NEW_TASK", 268435456))
                        ctx.startActivity(perm_intent)
                    return (
                        False,
                        "Kurulum izni gerekiyor: 'Bu kaynaktan izin ver' seçeneğini açıp tekrar 'İndir ve Kur' düğmesine basın.",
                    )

            cache_dir = Path(ctx.getCacheDir().getAbsolutePath()) / "emt-updates"
            cache_dir.mkdir(parents=True, exist_ok=True)
            clean_name = re.sub(r"[^A-Za-z0-9._-]+", "_", path_obj.name)
            clean_name = re.sub(r"\.{2,}", ".", clean_name).strip("._") or "update.apk"
            if not clean_name.lower().endswith(".apk"):
                clean_name = f"{clean_name}.apk"
            staged = cache_dir / clean_name
            try:
                same_file = path_obj.resolve() == staged.resolve()
            except OSError:
                same_file = False
            if not same_file:
                tmp = cache_dir / f".{os.getpid()}.{threading.get_ident()}.{clean_name}.tmp"
                try:
                    shutil.copyfile(path_obj, tmp)
                    os.replace(tmp, staged)
                finally:
                    if tmp.exists():
                        try:
                            tmp.unlink()
                        except OSError:
                            pass

            apk_uri = Uri.parse(f"content://{pkg}.epubprovider/updates/{quote(staged.name)}")
            install_intent = Intent(Intent.ACTION_VIEW)
            install_intent.setDataAndType(apk_uri, JavaString("application/vnd.android.package-archive"))
            grant_flag = getattr(Intent, "FLAG_GRANT_READ_URI_PERMISSION", 1)
            new_task_flag = getattr(Intent, "FLAG_ACTIVITY_NEW_TASK", 268435456)
            install_intent.addFlags(grant_flag | new_task_flag)
            if activity is not None:
                activity.startActivity(install_intent)
            else:
                ctx.startActivity(install_intent)
            return True, f"Yükleyici açılıyor: {staged.name}"
        except Exception as exc:
            self.logger.warning(f"APK kurulumu başlatılamadı ({path_obj.name}): {exc}")
            return False, f"APK kurulumu başlatılamadı ({exc})"

    def acquire_locks(self, timeout_ms: int = 3 * 60 * 60 * 1000):
        if not self._init_android_handles():
            return
        try:
            from jnius import autoclass, cast

            Context = autoclass("android.content.Context")
            PowerManager = autoclass("android.os.PowerManager")
            WifiManager = autoclass("android.net.wifi.WifiManager")

            if self._wake_lock is None:
                pm = cast("android.os.PowerManager", self._context.getSystemService(Context.POWER_SERVICE))
                if pm:
                    self._wake_lock = pm.newWakeLock(
                        PowerManager.PARTIAL_WAKE_LOCK,
                        "EMTTranslator::TranslationWakeLock",
                    )
                    self._wake_lock.setReferenceCounted(False)

            if self._wake_lock and not self._wake_lock.isHeld():
                self._wake_lock.acquire(timeout_ms)
                self.logger.info("[Kilit] Android CPU WakeLock aktif edildi.")

            if self._wifi_lock is None:
                wm = cast("android.net.wifi.WifiManager", self._context.getSystemService(Context.WIFI_SERVICE))
                if wm:
                    self._wifi_lock = wm.createWifiLock(3, "EMTTranslator::TranslationWifiLock")
                    self._wifi_lock.setReferenceCounted(False)

            if self._wifi_lock and not self._wifi_lock.isHeld():
                self._wifi_lock.acquire()
        except Exception as exc:
            self.logger.debug(f"WakeLock/WifiLock alınamadı: {exc}")

    def release_locks(self):
        if not self.is_android:
            return
        try:
            if self._wake_lock and self._wake_lock.isHeld():
                self._wake_lock.release()
                self.logger.info("[Kilit] Android CPU WakeLock serbest bırakıldı.")
        except Exception:
            pass
        try:
            if self._wifi_lock and self._wifi_lock.isHeld():
                self._wifi_lock.release()
        except Exception:
            pass

    def update_progress_notification(
        self,
        title: str,
        body: str,
        current: int = 0,
        total: int = 100,
        indeterminate: bool = False,
    ):
        """Bildirim çubuğunu 0.45s hız sınırıyla (rate-limit) günceller, IPC darboğazını önler."""
        if not self._init_android_handles():
            return

        now = time.monotonic()
        if not indeterminate and current < total and (now - self._last_notif_ts) < 0.45:
            return
        self._last_notif_ts = now

        try:
            from jnius import autoclass

            NotificationBuilder = autoclass("android.app.Notification$Builder")
            JavaString = autoclass("java.lang.String")

            self._notif_manager.cancel(self.NOTIF_ID_COMPLETE)

            builder = NotificationBuilder(self._context, JavaString(self.CHANNEL_PROGRESS_ID))
            builder.setSmallIcon(self._icon_id)
            builder.setContentTitle(JavaString(str(title)[:80]))
            builder.setContentText(JavaString(str(body)[:120]))
            builder.setOngoing(True)
            builder.setOnlyAlertOnce(True)
            builder.setProgress(max(1, int(total)), max(0, int(current)), bool(indeterminate))

            if self._pending_intent is not None:
                builder.setContentIntent(self._pending_intent)

            self._notif_manager.notify(self.NOTIF_ID_PROGRESS, builder.build())
        except Exception as exc:
            self.logger.debug(f"İlerleme bildirimi güncellenemedi: {exc}")

    def finish_notification(self, title: str, body: str, success: bool = True):
        if not self._init_android_handles():
            return
        try:
            from jnius import autoclass

            NotificationBuilder = autoclass("android.app.Notification$Builder")
            JavaString = autoclass("java.lang.String")

            self._notif_manager.cancel(self.NOTIF_ID_PROGRESS)

            builder = NotificationBuilder(self._context, JavaString(self.CHANNEL_ALERT_ID))
            builder.setSmallIcon(self._icon_id)
            builder.setContentTitle(JavaString(str(title)[:80]))
            builder.setContentText(JavaString(str(body)[:140]))
            builder.setOngoing(False)
            builder.setAutoCancel(True)

            if self._pending_intent is not None:
                builder.setContentIntent(self._pending_intent)

            self._notif_manager.notify(self.NOTIF_ID_COMPLETE, builder.build())
        except Exception as exc:
            self.logger.debug(f"Bitiş bildirimi gönderilemedi: {exc}")

    def cancel_all(self):
        if not self._init_android_handles():
            return
        try:
            self._notif_manager.cancel(self.NOTIF_ID_PROGRESS)
            self._notif_manager.cancel(self.NOTIF_ID_COMPLETE)
        except Exception:
            pass



    NOTIF_ID_NEW_CHAPTER = 1003
    NOTIF_ID_SERVICE_CHECK = 1004
    ALARM_REQUEST_CODE = 2026

    def _init_service_context(self) -> bool:
        if not self.is_android:
            return False
        if self._context is not None and self._notif_manager is not None:
            return True
        if self._init_android_handles():
            return True
        try:
            from jnius import autoclass, cast
            PythonService = autoclass("org.kivy.android.PythonService")
            Context = autoclass("android.content.Context")
            BuildVersion = autoclass("android.os.Build$VERSION")
            service = PythonService.mService
            if service is None:
                return False
            self._context = service.getApplicationContext()
            self._notif_manager = cast(
                "android.app.NotificationManager",
                self._context.getSystemService(Context.NOTIFICATION_SERVICE),
            )
            app_info = self._context.getApplicationInfo()
            self._icon_id = int(app_info.icon) if app_info and app_info.icon else 17301659
            sdk_int = int(BuildVersion.SDK_INT)
            if self._pending_intent is None:
                self._pending_intent = self._build_launch_pending_intent(sdk_int)
            self._ensure_channels(sdk_int)
            return True
        except Exception as exc:
            self.logger.debug(f"Servis context başlatılamadı: {exc}")
            return False

    def start_ephemeral_service_notification(self, title: str, body: str):
        if not self._init_service_context():
            return
        try:
            from jnius import autoclass
            PythonService = autoclass("org.kivy.android.PythonService")
            NotificationBuilder = autoclass("android.app.Notification$Builder")
            JavaString = autoclass("java.lang.String")
            service = PythonService.mService
            if service is None or self.is_scheduled_update_check():
                return
            builder = NotificationBuilder(self._context, JavaString(self.CHANNEL_PROGRESS_ID))
            builder.setSmallIcon(self._icon_id)
            builder.setContentTitle(JavaString(str(title)[:80]))
            builder.setContentText(JavaString(str(body)[:120]))
            builder.setOngoing(True)
            builder.setOnlyAlertOnce(True)
            builder.setProgress(100, 0, True)
            service.startForeground(self.NOTIF_ID_SERVICE_CHECK, builder.build())
        except Exception as exc:
            self.logger.debug(f"Geçici servis bildirimi başlatılamadı: {exc}")

    def is_scheduled_update_check(self) -> bool:
        if not self.is_android:
            return False
        try:
            from jnius import autoclass, cast
            service = autoclass("org.kivy.android.PythonService").mService
            if service is None:
                return False
            job = cast("org.emt.background.UpdateCheckJobService", service)
            return bool(job.isScheduledCheck())
        except Exception:
            return False

    def stop_ephemeral_service(self):
        if not self.is_android:
            return
        try:
            from jnius import autoclass
            PythonService = autoclass("org.kivy.android.PythonService")
            service = PythonService.mService
            if service is not None:
                if self.is_scheduled_update_check():
                    from jnius import cast
                    cast("org.emt.background.UpdateCheckJobService", service).finishScheduledCheck()
                    return
                try:
                    service.stopForeground(True)
                except Exception:
                    pass
                service.stopSelf()
        except Exception:
            pass
        try:
            if self._notif_manager is not None:
                self._notif_manager.cancel(self.NOTIF_ID_SERVICE_CHECK)
        except Exception:
            pass

    def send_new_chapter_notification(self, title: str, body: str) -> bool:
        if not self._init_service_context():
            return False
        try:
            from jnius import autoclass
            sdk = int(autoclass('android.os.Build$VERSION').SDK_INT)
            if sdk >= 24 and not self._notif_manager.areNotificationsEnabled():
                return False
            if sdk >= 26:
                channel = self._notif_manager.getNotificationChannel(self.CHANNEL_ALERT_ID)
                if channel is None or int(channel.getImportance()) == 0:
                    return False
            NotificationBuilder = autoclass("android.app.Notification$Builder")
            JavaString = autoclass("java.lang.String")
            builder = NotificationBuilder(self._context, JavaString(self.CHANNEL_ALERT_ID))
            builder.setSmallIcon(self._icon_id)
            builder.setContentTitle(JavaString(str(title)[:80]))
            builder.setContentText(JavaString(str(body)[:140]))
            builder.setOngoing(False)
            builder.setAutoCancel(True)
            if self._pending_intent is not None:
                builder.setContentIntent(self._pending_intent)
            self._notif_manager.notify(self.NOTIF_ID_NEW_CHAPTER, builder.build())
            return True
        except Exception as exc:
            self.logger.debug(f"Yeni bölüm bildirimi gönderilemedi: {type(exc).__name__}")
            return False

    def schedule_update_check_alarm(self, interval_hours: int) -> bool:
        if not self.is_android:
            return True
        if not self._init_service_context():
            return False
        try:
            from jnius import autoclass, cast
            Context = autoclass("android.content.Context")
            PendingIntent = autoclass("android.app.PendingIntent")
            BuildVersion = autoclass("android.os.Build$VERSION")

            alarm_mgr = cast(
                "android.app.AlarmManager",
                self._context.getSystemService(Context.ALARM_SERVICE),
            )
            if alarm_mgr is None:
                return False

            pkg_name = self._context.getPackageName()
            service_cls = autoclass(f"{pkg_name}.ServiceEmtchecker")
            # p4a's PythonService requires paths/entrypoint/foreground extras.
            # A bare component Intent crashes before Python can start.
            intent = service_cls.getDefaultIntent(
                self._context, "", "EMT Translator", "Yeni bölümler kontrol ediliyor...", ""
            )

            sdk_int = int(BuildVersion.SDK_INT)
            pi_flags = PendingIntent.FLAG_UPDATE_CURRENT
            if sdk_int >= 23:
                pi_flags |= 67108864

            if sdk_int >= 26:
                pending = PendingIntent.getForegroundService(
                    self._context, self.ALARM_REQUEST_CODE, intent, pi_flags
                )
            else:
                pending = PendingIntent.getService(
                    self._context, self.ALARM_REQUEST_CODE, intent, pi_flags
                )

            # Remove alarms from older versions before switching to JobScheduler.
            alarm_mgr.cancel(pending)
            scheduler = autoclass("org.emt.background.UpdateCheckJobService")
            if not scheduler.schedule(self._context, int(interval_hours * 3600 * 1000)):
                return False
            if interval_hours <= 0:
                self.logger.info("[Takipçi]: Otomatik yeni bölüm kontrolü kapatıldı.")
            else:
                self.logger.info(f"[Takipçi]: Yeni bölüm kontrolü yaklaşık {interval_hours} saat arayla planlandı.")
            return True
        except Exception as exc:
            self.logger.debug(f"Yeni bölüm takibi planlanamadı: {exc}")
            return False


_bg_manager: Optional[AndroidBackgroundManager] = None


def get_background_manager() -> AndroidBackgroundManager:
    global _bg_manager
    if _bg_manager is None:
        _bg_manager = AndroidBackgroundManager()
    return _bg_manager
