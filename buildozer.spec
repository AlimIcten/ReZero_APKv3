[app]

title = EMT Translator
package.name = emttranslator
package.domain = org.emt
source.dir = .android-build/app
source.include_exts = py,png,jpg,kv,atlas,json,txt,ttf,otf,ttc,typed,java
source.exclude_dirs = tests,tools,bin,.buildozer,.buildozer_venv,.buildenv,checkpoints,output,logs,memory-bank,backups
source.exclude_patterns = *.md,*.pyc,*.tar.gz,emt.py,config.json.example,.env,.env.example,project_code_dump*.txt,update_project.py,apply_all_updates.py,user_settings.json
version = 1.4.2
# Monotonic Android versionCode (> legacy 3.5.0 = 102630500); increment on every release (1.3.2 -> 102640302).
android.numeric_version = 102640402
requirements = python3==3.14.2,kivy==2.3.1,pyjnius==1.7.0,certifi==2026.11.20,chardet==5.2.0
p4a.commit = 58d21141f17c889bf8585f5665921d72028f8831
# Keep app sources byte-identical so the finished APK can be checked against staging.
p4a.extra_args = --no-byte-compile-python --native-service=org.emt.background.TranslationForegroundService
p4a.hook = %(source.dir)s/android_native/p4a_hook.py
android.add_src = %(source.dir)s/android_native/org
icon.filename = %(source.dir)s/icon/app.png
presplash.filename = %(source.dir)s/icon/presplash.png
android.presplash_color = #0E1014
orientation = portrait
fullscreen = 0

android.permissions = RECEIVE_BOOT_COMPLETED,INTERNET,ACCESS_NETWORK_STATE,WAKE_LOCK,FOREGROUND_SERVICE,FOREGROUND_SERVICE_DATA_SYNC,POST_NOTIFICATIONS,REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,REQUEST_INSTALL_PACKAGES,READ_EXTERNAL_STORAGE,WRITE_EXTERNAL_STORAGE
android.api = 34
android.minapi = 26
android.build_tools_version = 37.0.0
android.ndk = 28c
android.enable_androidx = True
android.archs = arm64-v8a
android.accept_sdk_license = True
android.entrypoint = org.kivy.android.PythonActivity
services = Emtchecker:service/main.py:foreground:foregroundServiceType=dataSync

[buildozer]

log_level = 2
warn_on_root = 1
