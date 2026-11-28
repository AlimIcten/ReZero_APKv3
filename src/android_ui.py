"""Lazy Android permission and IME bridge; no Java dependency in screen code."""
import threading

_ANDROID_CONTENT_VIEW_ID = 0x01020002  # android.R.id.content


class AndroidImeMonitor:
    """Tracks Android IME overlap without resizing the SDL SurfaceView on API 30+."""

    def __init__(self, log):
        self._log = log
        self._lock = threading.Lock()
        self._mode = 'resize'
        self._ime_height = 0
        self._pending_refresh = False

    @property
    def mode(self) -> str:
        with self._lock:
            return self._mode

    @property
    def uses_insets(self) -> bool:
        return self.mode == 'insets'

    @property
    def ime_height(self) -> int:
        with self._lock:
            return self._ime_height

    def configure(self):
        """Use ADJUST_NOTHING + WindowInsets on API 30+, fallback to ADJUST_RESIZE below."""
        try:
            from android.runnable import run_on_ui_thread

            @run_on_ui_thread
            def _apply():
                try:
                    from jnius import autoclass
                    activity = autoclass('org.kivy.android.PythonActivity').mActivity
                    params = autoclass('android.view.WindowManager$LayoutParams')
                    sdk_int = 0
                    try:
                        sdk_int = int(autoclass('android.os.Build$VERSION').SDK_INT)
                    except Exception:
                        sdk_int = 0
                    if sdk_int >= 30 and hasattr(params, 'SOFT_INPUT_ADJUST_NOTHING'):
                        activity.getWindow().setSoftInputMode(params.SOFT_INPUT_ADJUST_NOTHING)
                        with self._lock:
                            self._mode = 'insets'
                            self._ime_height = 0
                    else:
                        activity.getWindow().setSoftInputMode(params.SOFT_INPUT_ADJUST_RESIZE)
                        with self._lock:
                            self._mode = 'resize'
                            self._ime_height = 0
                except Exception:
                    self._log('[Klavye]: Ekran boyutlandırması ayarlanamadı.')

            _apply()
        except Exception:
            self._log('[Klavye]: Ekran boyutlandırması ayarlanamadı.')

    def request_refresh(self):
        """Schedule a non-blocking UI-thread read of the current IME overlap in pixels."""
        if not self.uses_insets:
            return
        with self._lock:
            if self._pending_refresh:
                return
            self._pending_refresh = True
        try:
            from android.runnable import run_on_ui_thread

            @run_on_ui_thread
            def _read():
                overlap = None
                try:
                    java_cache = getattr(self, '_java_cache', None)
                    if java_cache is None:
                        from jnius import autoclass
                        java_cache = (
                            autoclass('org.kivy.android.PythonActivity'),
                            autoclass('android.view.WindowInsets$Type'),
                            autoclass('android.graphics.Rect')(),
                        )
                        self._java_cache = java_cache
                    python_activity, inset_type, rect = java_cache
                    activity = python_activity.mActivity
                    decor = activity.getWindow().getDecorView()
                    insets = decor.getRootWindowInsets() if decor is not None else None
                    if insets is not None:
                        ime_bottom = int(insets.getInsets(inset_type.ime()).bottom)
                        surface_bottom_offset = int(
                            insets.getInsets(inset_type.navigationBars()).bottom
                        )
                        try:
                            decor_h = int(decor.getHeight())
                            content = activity.findViewById(_ANDROID_CONTENT_VIEW_ID)
                            if content is not None and decor_h > 0:
                                if content.getGlobalVisibleRect(rect):
                                    surface_bottom_offset = max(0, decor_h - int(rect.bottom))
                        except Exception:
                            pass
                        overlap = max(0, ime_bottom - surface_bottom_offset)
                except Exception:
                    overlap = None
                finally:
                    with self._lock:
                        if overlap is not None:
                            self._ime_height = overlap
                        self._pending_refresh = False

            _read()
        except Exception:
            with self._lock:
                self._pending_refresh = False


def configure_android_keyboard(log):
    """Configure soft-input handling and return an AndroidImeMonitor instance."""
    monitor = AndroidImeMonitor(log)
    monitor.configure()
    return monitor


def request_android_permissions(log):
    try:
        from jnius import autoclass
        from android.permissions import Permission, request_permissions

        BuildVersion = autoclass("android.os.Build$VERSION")
        sdk_int = int(BuildVersion.SDK_INT)

        perms_to_request = []
        if sdk_int >= 33:
            post_notif = getattr(Permission, "POST_NOTIFICATIONS", "android.permission.POST_NOTIFICATIONS")
            perms_to_request.append(post_notif)
        elif sdk_int < 29:
            perms_to_request.extend([
                Permission.READ_EXTERNAL_STORAGE,
                Permission.WRITE_EXTERNAL_STORAGE,
            ])

        if perms_to_request:
            def permissions_callback(permissions, grant_results):
                if all(grant_results):
                    log("[İzin]: Bildirim ve sistem izinleri onaylandı.")
                else:
                    log("[Bilgi]: Bazı izinler reddedildi; uygulama çalışmaya devam eder.")

            request_permissions(perms_to_request, permissions_callback)

        if sdk_int >= 29:
            log(
                f"[Android API {sdk_int}]: MediaStore ve Arka Plan Bildirimi hazır."
            )
    except Exception as e:
        log(f"[İzin Kontrolü]: {e}")
