"""Configure native services and user-data-only Android backups."""
from pathlib import Path
import xml.etree.ElementTree as ET

SERVICE = 'org.emt.background.TranslationForegroundService'
UPDATE_SERVICE = 'org.emt.background.UpdateCheckJobService'
EPUB_PROVIDER = 'org.emt.background.EpubContentProvider'
ANDROID = '{http://schemas.android.com/apk/res/android}'


def configure_manifest(path):
    path = Path(path)
    tree = ET.parse(path)
    matches = [service for service in tree.findall('./application/service')
               if service.get(ANDROID + 'name') == SERVICE]
    if len(matches) != 1 or matches[0].get(ANDROID + 'process') is not None:
        raise ValueError('Native translation service must exist once in the application process')
    service = matches[0]
    service.set(ANDROID + 'exported', 'false')
    service.set(ANDROID + 'foregroundServiceType', 'dataSync')
    service.set(ANDROID + 'stopWithTask', 'true')
    application = tree.find('./application')
    application.set(ANDROID + 'fullBackupContent', '@xml/emt_backup_rules')
    application.set(ANDROID + 'dataExtractionRules', '@xml/emt_data_extraction_rules')
    for perm in tree.findall('./uses-permission'):
        perm_name = perm.get(ANDROID + 'name') or ''
        if perm_name in (
            'android.permission.READ_EXTERNAL_STORAGE',
            'android.permission.WRITE_EXTERNAL_STORAGE',
        ):
            perm.set(ANDROID + 'maxSdkVersion', '28')
    for svc in application.findall('service'):
        svc_name = svc.get(ANDROID + 'name') or ''
        if svc_name.endswith('.ServiceEmtchecker'):
            svc.set(ANDROID + 'exported', 'false')
    jobs = [item for item in application.findall('service')
            if item.get(ANDROID + 'name') == UPDATE_SERVICE]
    if len(jobs) > 1:
        raise ValueError('Duplicate update check job service')
    job = jobs[0] if jobs else ET.SubElement(application, 'service')
    job.attrib = {ANDROID + 'name': UPDATE_SERVICE, ANDROID + 'exported': 'true',
                  ANDROID + 'permission': 'android.permission.BIND_JOB_SERVICE',
                  ANDROID + 'process': ':update_checker'}
    pkg = tree.getroot().get('package') or ''
    authority = f'{pkg}.epubprovider' if pkg else '${applicationId}.epubprovider'
    providers = [item for item in application.findall('provider')
                 if item.get(ANDROID + 'name') == EPUB_PROVIDER]
    provider = providers[0] if providers else ET.SubElement(application, 'provider')
    provider.attrib = {
        ANDROID + 'name': EPUB_PROVIDER,
        ANDROID + 'authorities': authority,
        ANDROID + 'exported': 'false',
        ANDROID + 'grantUriPermissions': 'true',
    }
    ET.register_namespace('android', ANDROID[1:-1])
    tree.write(path, encoding='utf-8', xml_declaration=True)


def _configure_presplash_resources(root: Path) -> None:
    """Align pre-splash / Android 12+ splash screen background with #0E1014 and handle PNG presplash."""
    res_root = root / 'src/main/res'
    values_dir = res_root / 'values'
    values_v31_dir = res_root / 'values-v31'
    values_dir.mkdir(parents=True, exist_ok=True)
    values_v31_dir.mkdir(parents=True, exist_ok=True)

    colors_root = ET.Element('resources')
    bg_color = ET.SubElement(colors_root, 'color', name='emt_presplash_bg')
    bg_color.text = '#0E1014'
    ET.ElementTree(colors_root).write(
        values_dir / 'colors.xml', encoding='utf-8', xml_declaration=True
    )

    cutout_items = [('android:windowNoTitle', 'true')]
    strings_path = values_dir / 'strings.xml'
    if strings_path.is_file():
        strings_tree = ET.parse(strings_path)
        strings_root = strings_tree.getroot()
        style = next(
            (elem for elem in strings_root.findall('./style') if elem.get('name') == 'KivySupportCutout'),
            None,
        )
        if style is not None:
            existing_names = {item.get('name') for item in style.findall('./item')}
            if 'android:windowBackground' not in existing_names:
                bg_item = ET.SubElement(style, 'item', name='android:windowBackground')
                bg_item.text = '@color/emt_presplash_bg'
                strings_tree.write(strings_path, encoding='utf-8', xml_declaration=True)
            cutout_items = [
                (item.get('name'), item.text or '')
                for item in style.findall('./item')
                if item.get('name')
            ]

    styles_v31_root = ET.Element('resources')
    style_v31 = ET.SubElement(styles_v31_root, 'style', name='KivySupportCutout')
    seen_v31 = set()
    for name, text in cutout_items:
        item = ET.SubElement(style_v31, 'item', name=name)
        item.text = text
        seen_v31.add(name)
    for name, text in (
        ('android:windowBackground', '@color/emt_presplash_bg'),
        ('android:windowSplashScreenBackground', '@color/emt_presplash_bg'),
    ):
        if name not in seen_v31:
            item = ET.SubElement(style_v31, 'item', name=name)
            item.text = text
    ET.ElementTree(styles_v31_root).write(
        values_v31_dir / 'styles.xml', encoding='utf-8', xml_declaration=True
    )

    jpg_presplash = res_root / 'drawable/presplash.jpg'
    png_presplash = res_root / 'drawable/presplash.png'
    if jpg_presplash.is_file() and jpg_presplash.read_bytes()[:8] == b'\x89PNG\r\n\x1a\n':
        jpg_presplash.replace(png_presplash)


def after_apk_build(toolchain):
    root = Path(toolchain._dist.dist_dir)
    # p4a's extracted Python runtime lives in files/app. Backing it up exhausts
    # Auto Backup's quota before even a small user's data set can be saved.
    resources = root / 'src/main/res/xml'
    resources.mkdir(parents=True, exist_ok=True)
    def include_user_data(parent):
        ET.SubElement(parent, 'include', domain='file', path='emt-data/')
        for excluded in (
            'emt-data/logs/',
            'emt-data/gemini_api_key.enc',
            'emt-data/.settings-transaction.json',
            'emt-data/.jobs/',
            'emt-data/.configuration.lock',
            'emt-data/.gemini_api_key.enc.lock',
            'emt-data/.emt-storage.lock',
            'emt-data/.api-budget.json.lock',
            'emt-data/.chapter_titles_cache.json.lock',
            'emt-data/.resume_cursor.json.lock',
            'emt-data/.release_tracker.json.lock',
            'emt-data/.user_glossary.json.lock',
            'emt-data/.user_settings.json.lock',
            'emt-data/.read_status.json.lock',
            'emt-data/.arc_translations.json.lock',
            'emt-data/.illustrations_index.json.lock',
            'emt-data/illustrations_index.json',
            'emt-data/illustrations_cache/',
            'emt-data/checkpoints/.checkpoint.lock',
            'emt-data/checkpoints/_metadata_index.json',
        ):
            ET.SubElement(parent, 'exclude', domain='file', path=excluded)

    legacy = ET.Element('full-backup-content')
    include_user_data(legacy)
    modern = ET.Element('data-extraction-rules')
    for mode in ('cloud-backup', 'device-transfer'):
        include_user_data(ET.SubElement(modern, mode))
    for name, rules in (
        ('emt_backup_rules', legacy),
        ('emt_data_extraction_rules', modern),
    ):
        ET.ElementTree(rules).write(resources / (name + '.xml'), encoding='utf-8', xml_declaration=True)
    _configure_presplash_resources(root)
    for relative in ('src/main/AndroidManifest.xml', 'AndroidManifest.xml'):
        configure_manifest(root / relative)
