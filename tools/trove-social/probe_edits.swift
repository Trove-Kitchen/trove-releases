import AppKit
import ApplicationServices
import CoreGraphics
import Foundation

guard CommandLine.arguments.count == 2,
      let app = Bundle(path: CommandLine.arguments[1]),
      let bundleID = app.bundleIdentifier,
      let process = NSRunningApplication.runningApplications(withBundleIdentifier: bundleID).first
else {
    FileHandle.standardError.write(Data("Edits must be running before the probe.\n".utf8))
    exit(1)
}

let appAX = AXUIElementCreateApplication(process.processIdentifier)
AXUIElementSetMessagingTimeout(appAX, 3)
var windows: CFTypeRef?
let windowStatus = AXUIElementCopyAttributeValue(appAX, kAXWindowsAttribute as CFString, &windows)
let onScreen = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID)
    as? [[String: Any]] ?? []
let appWindows = onScreen.filter {
    ($0[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value == process.processIdentifier
}
let appVersion = app.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String
let scriptingDefinition = app.object(forInfoDictionaryKey: "OSAScriptingDefinition") as? String

func minimizedState(_ window: AXUIElement) -> Bool? {
    var value: CFTypeRef?
    let status = AXUIElementCopyAttributeValue(window, kAXMinimizedAttribute as CFString, &value)
    return status == .success ? value as? Bool : nil
}

func waitForState(_ window: AXUIElement, minimized: Bool) -> Bool {
    for _ in 0..<20 {
        if minimizedState(window) == minimized { return true }
        Thread.sleep(forTimeInterval: 0.1)
    }
    return false
}

func verifyWindowControl(_ window: AXUIElement) -> [String: Any] {
    guard minimizedState(window) == false else {
        return ["tested": false, "reason": "A non-minimized window was unavailable."]
    }
    let attribute = kAXMinimizedAttribute as CFString
    let minimize = AXUIElementSetAttributeValue(window, attribute, kCFBooleanTrue)
    guard minimize == .success else {
        return ["tested": true, "minimize_status": minimize.rawValue]
    }
    let observedMinimized = waitForState(window, minimized: true)
    let restore = AXUIElementSetAttributeValue(window, attribute, kCFBooleanFalse)
    return [
        "tested": true,
        "observed_minimized": observedMinimized,
        "restore_status": restore.rawValue,
        "observed_restored": restore == .success && waitForState(window, minimized: false),
    ]
}

var report: [String: Any] = [
    "app_version": appVersion ?? "unknown",
    "scripting_definition_declared": scriptingDefinition != nil,
    "accessibility_trusted": AXIsProcessTrusted(),
    "event_posting_preflight": CGPreflightPostEventAccess(),
    "accessibility_window_status": windowStatus.rawValue,
    "on_screen_windows": appWindows.count,
]
if windowStatus == .success, let elements = windows as? [AXUIElement] {
    report["accessibility_windows"] = elements.count
    if let firstWindow = elements.first {
        report["window_control"] = verifyWindowControl(firstWindow)
    }
}
let json = try JSONSerialization.data(withJSONObject: report, options: [.prettyPrinted, .sortedKeys])
print(String(decoding: json, as: UTF8.self))
