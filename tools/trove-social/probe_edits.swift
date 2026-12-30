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
}
let json = try JSONSerialization.data(withJSONObject: report, options: [.prettyPrinted, .sortedKeys])
print(String(decoding: json, as: UTF8.self))
