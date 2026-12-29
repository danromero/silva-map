"""Generate the Xcode project and scripts/ExportOptions.plist. MapLibre is its one package.

The folders, targets and scheme are always named Silva. What belongs to one owner comes from property.toml: the Apple team, bundle IDs,
names, sign-in link and library folder from [ios], the hosts from [deploy], the color from [brand]."""
from pathlib import Path
import hashlib
import json
import re

import deploy_config
import property_config

REPO = Path(__file__).resolve().parents[1]
ROOT = REPO / 'ios'
APP = 'Silva'
CONFIG = property_config.load(REPO)
TEAM = CONFIG.ios.team_id
# Debug is a separate app, so a local install never replaces the TestFlight copy or its data.
APP_BY_MODE = {
    'Debug': {'PRODUCT_BUNDLE_IDENTIFIER': CONFIG.ios.bundle_id + '.dev', 'APP_DISPLAY_NAME': CONFIG.ios.dev_name,
              'ASSETCATALOG_COMPILER_APPICON_NAME': 'AppIconDev'},
    'Release': {'PRODUCT_BUNDLE_IDENTIFIER': CONFIG.ios.bundle_id, 'APP_DISPLAY_NAME': CONFIG.ios.app_name,
                'ASSETCATALOG_COMPILER_APPICON_NAME': 'AppIcon'},
}
ICONS = sorted({app['ASSETCATALOG_COMPILER_APPICON_NAME'] for app in APP_BY_MODE.values()})
# The lock-screen readout. Apple requires its bundle ID to sit under the app's, and its build number to match.
ACTIVITY = APP + 'LiveActivity'
ACTIVITY_BY_MODE = {mode: {'PRODUCT_BUNDLE_IDENTIFIER': app['PRODUCT_BUNDLE_IDENTIFIER'] + '.LiveActivity',
                           'APP_DISPLAY_NAME': app['APP_DISPLAY_NAME']} for mode, app in APP_BY_MODE.items()}
# The one source the app and the Live Activity both compile.
ACTIVITY_SHARED = APP + '/HikeActivityAttributes.swift'
# What Info.plist passes on to Deployment.swift.
DEPLOYMENT = {'SILVA_MAP_HOST': CONFIG.deploy.map_host, 'SILVA_CHECK_HOST': CONFIG.deploy.check_host, 'SILVA_URL_SCHEME': CONFIG.ios.url_scheme,
              'SILVA_DATA_FOLDER': CONFIG.ios.data_folder, 'SILVA_BRAND_COLOR': CONFIG.brand.color,
              'SILVA_SWITCH_DARK': deploy_config.switch_dark(CONFIG.brand.color)}


def current_build():
    """scripts/testflight.sh owns the build number, so regenerating must keep it."""
    project = ROOT / f'{APP}.xcodeproj/project.pbxproj'
    found = re.search(r'"CURRENT_PROJECT_VERSION" = "(\d+)";', project.read_text()) if project.exists() else None
    return found.group(1) if found else '1'


def identifier(name):
    return hashlib.sha1(name.encode()).hexdigest()[:24].upper()


def export_options():
    """What scripts/testflight.sh uploads with."""
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>method</key><string>app-store-connect</string>
	<key>destination</key><string>upload</string>
	<key>signingStyle</key><string>automatic</string>
	<key>teamID</key><string>{TEAM}</string>
	<key>manageAppVersionAndBuildNumber</key><false/>
</dict>
</plist>
'''


def generate():
    missing = [name for name, value in {'[ios] team_id': TEAM, '[ios] bundle_id': CONFIG.ios.bundle_id, '[deploy] map_host': CONFIG.deploy.map_host,
                                        '[deploy] check_host': CONFIG.deploy.check_host}.items() if not value]
    if missing:
        raise SystemExit(f"The app needs {', '.join(missing)} in property.toml.")
    build = current_build()
    objects = {}
    def add(name, value):
        uid = identifier(name)
        objects[uid] = value
        return uid
    def ref(name): return identifier(name)
    def q(value): return json.dumps(str(value))
    appfiles = sorted((ROOT / APP).glob('*.swift'))
    testfiles = sorted((ROOT / f'{APP}Tests').glob('*.swift'))
    uifiles = sorted((ROOT / f'{APP}UITests').glob('*.swift'))
    activityfiles = sorted((ROOT / ACTIVITY).glob('*.swift'))
    for file in appfiles + testfiles + uifiles + activityfiles:
        name = str(file.relative_to(ROOT))
        add(name, f'{{isa = PBXFileReference; lastKnownFileType = sourcecode.swift; path = {q(name)}; sourceTree = SOURCE_ROOT;}}')
        add('build:' + name, f'{{isa = PBXBuildFile; fileRef = {ref(name)};}}')
    add('activity:' + ACTIVITY_SHARED, f'{{isa = PBXBuildFile; fileRef = {ref(ACTIVITY_SHARED)};}}')
    # The home map is never in the app: only tests carry a copy. A phone downloads it after connecting.
    # A repository without a map of its own has none to carry.
    home_map = ['Map'] if (ROOT / 'HomeMap').is_dir() else []
    add('Map', '{isa = PBXFileReference; lastKnownFileType = folder; path = HomeMap; sourceTree = SOURCE_ROOT;}')
    add('Sample', f'{{isa = PBXFileReference; lastKnownFileType = folder; path = {APP}/Resources/Sample; sourceTree = SOURCE_ROOT;}}')
    add('Assets', f'{{isa = PBXFileReference; lastKnownFileType = folder.assetcatalog; path = {APP}/Assets.xcassets; sourceTree = SOURCE_ROOT;}}')
    # Icon Composer documents. Each build compiles only the one its ASSETCATALOG_COMPILER_APPICON_NAME names.
    for icon in ICONS:
        add(icon, f'{{isa = PBXFileReference; lastKnownFileType = folder.iconcomposer.icon; path = {APP}/{icon}.icon; sourceTree = SOURCE_ROOT;}}')
    add('MapLibrePackage', '{isa = XCRemoteSwiftPackageReference; repositoryURL = "https://github.com/maplibre/maplibre-gl-native-distribution"; requirement = {kind = exactVersion; version = 7.0.0;};}')
    add('MapLibreProduct', f'{{isa = XCSwiftPackageProductDependency; package = {ref("MapLibrePackage")}; productName = MapLibre;}}')
    add('build:MapLibre', f'{{isa = PBXBuildFile; productRef = {ref("MapLibreProduct")};}}')
    for resource in home_map + ['Sample', 'Assets'] + ICONS:
        add('build:' + resource, f'{{isa = PBXBuildFile; fileRef = {ref(resource)};}}')
    targets = [APP, f'{APP}Tests', f'{APP}UITests']
    for target in targets:
        product = 'app' if target == APP else 'xctest'
        add('product:' + target, f'{{isa = PBXFileReference; explicitFileType = {"wrapper.application" if product == "app" else "wrapper.cfbundle"}; path = {target}.{product}; sourceTree = BUILT_PRODUCTS_DIR;}}')
    add('product:' + ACTIVITY, f'{{isa = PBXFileReference; explicitFileType = "wrapper.app-extension"; path = {ACTIVITY}.appex; sourceTree = BUILT_PRODUCTS_DIR;}}')
    add('embed:' + ACTIVITY, f'{{isa = PBXBuildFile; fileRef = {ref("product:" + ACTIVITY)}; settings = {{ATTRIBUTES = (RemoveHeadersOnCopy,);}};}}')
    # 13 is the app's PlugIns folder, where the system looks for extensions.
    add('embed', f'{{isa = PBXCopyFilesBuildPhase; buildActionMask = 2147483647; dstPath = ""; dstSubfolderSpec = 13; files = ({ref("embed:" + ACTIVITY)}); name = "Embed Foundation Extensions"; runOnlyForDeploymentPostprocessing = 0;}}')
    files = [ref(str(f.relative_to(ROOT))) for f in appfiles + testfiles + uifiles + activityfiles] + [ref(name) for name in home_map + ['Sample', 'Assets']] + [ref(icon) for icon in ICONS] + [ref('products')]
    add('group', '{isa = PBXGroup; children = (' + ','.join(files) + '); sourceTree = "<group>";}')
    add('products', '{isa = PBXGroup; name = Products; children = (' + ','.join(ref('product:' + t) for t in targets + [ACTIVITY]) + '); sourceTree = "<group>";}')
    base = {'SDKROOT': 'iphoneos', 'IPHONEOS_DEPLOYMENT_TARGET': '18.0', 'SWIFT_VERSION': '5.0',
            'CLANG_ENABLE_MODULES': 'YES', 'ENABLE_TESTABILITY': 'YES', 'TARGETED_DEVICE_FAMILY': '1,2',  # iPhone and iPad, Dan's yes on December 2 (plans/ipad-plan.md)
           
            'SUPPORTED_PLATFORMS': 'iphoneos iphonesimulator', 'CODE_SIGN_STYLE': 'Automatic',
            'DEVELOPMENT_TEAM': TEAM, 'SWIFT_STRICT_CONCURRENCY': 'targeted'}
    def configs(owner, extra, by_mode={}):
        for mode in ['Debug', 'Release']:
            settings = base | extra | by_mode.get(mode, {}) | {'SWIFT_OPTIMIZATION_LEVEL': '-Onone' if mode == 'Debug' else '-O',
                                      'DEBUG_INFORMATION_FORMAT': 'dwarf' if mode == 'Debug' else 'dwarf-with-dsym'}
            if mode == 'Debug': settings['SWIFT_ACTIVE_COMPILATION_CONDITIONS'] = 'DEBUG'
            add(owner + mode, '{isa = XCBuildConfiguration; name = ' + mode + '; buildSettings = {' + ''.join(q(k) + ' = ' + q(v) + ';' for k, v in settings.items()) + '};}')
        return add(owner + 'configs', '{isa = XCConfigurationList; buildConfigurations = (' + ','.join(ref(owner + m) for m in ['Debug', 'Release']) + '); defaultConfigurationIsVisible = 0; defaultConfigurationName = Release;}')
    for target, sources in zip(targets, [appfiles, testfiles, uifiles]):
        add(target + 'sources', '{isa = PBXSourcesBuildPhase; buildActionMask = 2147483647; files = (' + ','.join(ref('build:' + str(f.relative_to(ROOT))) for f in sources) + '); runOnlyForDeploymentPostprocessing = 0;}')
        add(target + 'frameworks', '{isa = PBXFrameworksBuildPhase; buildActionMask = 2147483647; files = (' + (ref('build:MapLibre') if target == APP else '') + '); runOnlyForDeploymentPostprocessing = 0;}')
        resources = {APP: [ref('build:Sample'), ref('build:Assets')] + [ref('build:' + icon) for icon in ICONS], f'{APP}Tests': [ref('build:' + name) for name in home_map]}.get(target, [])
        add(target + 'resources', '{isa = PBXResourcesBuildPhase; buildActionMask = 2147483647; files = (' + ','.join(resources) + '); runOnlyForDeploymentPostprocessing = 0;}')
        extra = {'PRODUCT_NAME': '$(TARGET_NAME)', 'PRODUCT_BUNDLE_IDENTIFIER': CONFIG.ios.bundle_id + target.removeprefix(APP).lower()}
        if target == APP:
            extra |= DEPLOYMENT | {'INFOPLIST_FILE': f'{APP}/Info.plist', 'GENERATE_INFOPLIST_FILE': 'NO',
                      'INFOPLIST_KEY_UIApplicationSceneManifest_Generation': 'YES', 'CURRENT_PROJECT_VERSION': build, 'MARKETING_VERSION': '1.0',
                      # MapLibre is an embedded framework; without this the app dies at launch on a real device.
                      'LD_RUNPATH_SEARCH_PATHS': '$(inherited) @executable_path/Frameworks'}
        else:
            extra |= {'GENERATE_INFOPLIST_FILE': 'YES'}
            if target == f'{APP}Tests': extra |= {'TEST_HOST': f'$(BUILT_PRODUCTS_DIR)/{APP}.app/{APP}', 'BUNDLE_LOADER': '$(TEST_HOST)'}
            else: extra |= {'TEST_TARGET_NAME': APP}
        configuration = configs(target, extra, APP_BY_MODE if target == APP else {})
        dependencies = []
        depends_on = ACTIVITY if target == APP else APP
        proxy = add(target + 'proxy', f'{{isa = PBXContainerItemProxy; containerPortal = {ref("project")}; proxyType = 1; remoteGlobalIDString = {ref(depends_on)}; remoteInfo = {depends_on};}}')
        dependencies.append(add(target + 'dependency', f'{{isa = PBXTargetDependency; target = {ref(depends_on)}; targetProxy = {proxy};}}'))
        kind = 'application' if target == APP else 'bundle.unit-test' if target == f'{APP}Tests' else 'bundle.ui-testing'
        package_link = f' packageProductDependencies = ({ref("MapLibreProduct")});' if target == APP else ''
        embed = ',' + ref('embed') if target == APP else ''
        add(target, f'{{isa = PBXNativeTarget; buildConfigurationList = {configuration}; buildPhases = ({ref(target+"sources")},{ref(target+"frameworks")},{ref(target+"resources")}{embed}); buildRules = ();{package_link} dependencies = ({",".join(dependencies)}); name = {target}; productName = {target}; productReference = {ref("product:"+target)}; productType = "com.apple.product-type.{kind}";}}')
    # The Live Activity is built by the app, so the scheme and both scripts get it without being told.
    add(ACTIVITY + 'sources', '{isa = PBXSourcesBuildPhase; buildActionMask = 2147483647; files = (' + ','.join([ref('build:' + str(f.relative_to(ROOT))) for f in activityfiles] + [ref('activity:' + ACTIVITY_SHARED)]) + '); runOnlyForDeploymentPostprocessing = 0;}')
    add(ACTIVITY + 'frameworks', '{isa = PBXFrameworksBuildPhase; buildActionMask = 2147483647; files = (); runOnlyForDeploymentPostprocessing = 0;}')
    add(ACTIVITY + 'resources', '{isa = PBXResourcesBuildPhase; buildActionMask = 2147483647; files = (); runOnlyForDeploymentPostprocessing = 0;}')
    activity_configuration = configs(ACTIVITY, {'PRODUCT_NAME': '$(TARGET_NAME)', 'INFOPLIST_FILE': ACTIVITY + '/Info.plist', 'GENERATE_INFOPLIST_FILE': 'NO',
                                                'CURRENT_PROJECT_VERSION': build, 'MARKETING_VERSION': '1.0', 'APPLICATION_EXTENSION_API_ONLY': 'YES',
                                                'LD_RUNPATH_SEARCH_PATHS': '$(inherited) @executable_path/Frameworks @executable_path/../../Frameworks'}, ACTIVITY_BY_MODE)
    add(ACTIVITY, f'{{isa = PBXNativeTarget; buildConfigurationList = {activity_configuration}; buildPhases = ({ref(ACTIVITY+"sources")},{ref(ACTIVITY+"frameworks")},{ref(ACTIVITY+"resources")}); buildRules = (); dependencies = (); name = {ACTIVITY}; productName = {ACTIVITY}; productReference = {ref("product:"+ACTIVITY)}; productType = "com.apple.product-type.app-extension";}}')
    projectconfigs = configs('project', {})
    add('project', f'{{isa = PBXProject; attributes = {{LastUpgradeCheck = 2700; BuildIndependentTargetsInParallel = YES;}}; buildConfigurationList = {projectconfigs}; packageReferences = ({ref("MapLibrePackage")}); compatibilityVersion = "Xcode 14.0"; developmentRegion = en; hasScannedForEncodings = 0; knownRegions = (en,Base); mainGroup = {ref("group")}; productRefGroup = {ref("products")}; projectDirPath = ""; projectRoot = ""; targets = ({",".join(ref(t) for t in targets + [ACTIVITY])});}}')
    project = ROOT / f'{APP}.xcodeproj'
    project.mkdir(exist_ok=True)
    text = '// !$*UTF8*$!\n{archiveVersion = 1; classes = {}; objectVersion = 56; objects = {\n'
    text += '\n'.join(uid + ' = ' + value + ';' for uid, value in objects.items())
    text += '\n}; rootObject = ' + ref('project') + ';}\n'
    (project / 'project.pbxproj').write_text(text)
    schemes = project / 'xcshareddata/xcschemes'
    schemes.mkdir(parents=True, exist_ok=True)
    def buildable(target):
        return f'<BuildableReference BuildableIdentifier="primary" BlueprintIdentifier="{ref(target)}" BuildableName="{target}.{"app" if target==APP else "xctest"}" BlueprintName="{target}" ReferencedContainer="container:{APP}.xcodeproj"/>'
    scheme = '<?xml version="1.0" encoding="UTF-8"?><Scheme LastUpgradeVersion="2700" version="1.3"><BuildAction parallelizeBuildables="YES" buildImplicitDependencies="YES"><BuildActionEntries>'
    scheme += ''.join('<BuildActionEntry buildForTesting="YES" buildForRunning="'+('YES' if t==APP else 'NO')+'" buildForProfiling="NO" buildForArchiving="'+('YES' if t==APP else 'NO')+'" buildForAnalyzing="YES">'+buildable(t)+'</BuildActionEntry>' for t in targets)
    scheme += '</BuildActionEntries></BuildAction><TestAction buildConfiguration="Debug" shouldUseLaunchSchemeArgsEnv="YES"><Testables>'
    scheme += ''.join('<TestableReference skipped="NO">'+buildable(t)+'</TestableReference>' for t in targets[1:])
    scheme += '</Testables></TestAction><LaunchAction buildConfiguration="Debug" selectedDebuggerIdentifier="Xcode.DebuggerFoundation.Debugger.LLDB" selectedLauncherIdentifier="Xcode.IDEFoundation.Launcher.LLDB" launchStyle="0" useCustomWorkingDirectory="NO" ignoresPersistentStateOnLaunch="NO" debugDocumentVersioning="YES" debugServiceExtension="internal" allowLocationSimulation="YES"><BuildableProductRunnable runnableDebuggingMode="0">'+buildable(APP)+'</BuildableProductRunnable></LaunchAction><ProfileAction buildConfiguration="Release" shouldUseLaunchSchemeArgsEnv="YES"/><AnalyzeAction buildConfiguration="Debug"/><ArchiveAction buildConfiguration="Release" revealArchiveInOrganizer="YES"/></Scheme>'
    (schemes / f'{APP}.xcscheme').write_text(scheme)
    (REPO / 'scripts/ExportOptions.plist').write_text(export_options())
    print(f'Generated ios/{APP}.xcodeproj (team {TEAM}, automatic signing, build {build}).')


if __name__ == '__main__':
    generate()
