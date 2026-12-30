import AppKit
import ApplicationServices
import CoreImage
import Foundation
import Vision

struct Label {
    let text: String
    let bounds: CGRect
}

struct Screen {
    let labels: [Label]

    func find(_ choices: [String]) -> Label? {
        for choice in choices {
            if let label = labels.first(where: { $0.text == choice }) { return label }
        }
        return nil
    }

    func contains(_ fragment: String) -> Bool {
        labels.contains { $0.text.contains(fragment) }
    }
}

guard CommandLine.arguments.count == 3,
      let edits = NSRunningApplication.runningApplications(withBundleIdentifier: "com.burbn.basel.mac").first
else { exit(2) }

let work = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
let deadline = Date().addingTimeInterval(Double(CommandLine.arguments[2]) ?? 600)
let frame = work.appendingPathComponent("status.png")
let outcome = work.appendingPathComponent("outcome.txt")
let fixture = work.appendingPathComponent("input/Trove-Test-Clip.mp4")
let output = work.appendingPathComponent("output", isDirectory: true)
let source = CGEventSource(stateID: .combinedSessionState)
let axApp = AXUIElementCreateApplication(edits.processIdentifier)
AXUIElementSetMessagingTimeout(axApp, 1)
let joinApproved = ProcessInfo.processInfo.environment["EDITS_JOIN_APPROVED"] == "true"

func stage(_ message: String) {
    try? (message + "\n").write(to: outcome, atomically: true, encoding: .utf8)
    print(message)
    fflush(stdout)
}

func recognize(_ handler: VNImageRequestHandler) throws -> Screen {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    try handler.perform([request])
    return Screen(labels: (request.results ?? []).compactMap { observation in
        guard let value = observation.topCandidates(1).first else { return nil }
        return Label(text: value.string.lowercased().trimmingCharacters(in: .whitespaces),
                     bounds: observation.boundingBox)
    })
}

func screen() -> Screen {
    let capture = Process()
    capture.executableURL = URL(fileURLWithPath: "/usr/sbin/screencapture")
    capture.arguments = ["-x", "-m", frame.path]
    capture.standardError = FileHandle.nullDevice
    do {
        try capture.run()
        capture.waitUntilExit()
        guard capture.terminationStatus == 0 else { return Screen(labels: []) }
        return try recognize(VNImageRequestHandler(url: frame))
    } catch {
        return Screen(labels: [])
    }
}

func wait(_ seconds: Double, for condition: (Screen) -> Bool) -> Screen? {
    let until = min(deadline, Date().addingTimeInterval(seconds))
    repeat {
        let current = screen()
        if condition(current) { return current }
        Thread.sleep(forTimeInterval: 1)
    } while Date() < until
    return nil
}

func click(_ label: Label) {
    let display = CGDisplayBounds(CGMainDisplayID())
    let point = CGPoint(x: display.minX + label.bounds.midX * display.width,
                        y: display.minY + (1 - label.bounds.midY) * display.height)
    for type in [CGEventType.leftMouseDown, .leftMouseUp] {
        CGEvent(mouseEventSource: source, mouseType: type, mouseCursorPosition: point,
                mouseButton: .left)?.post(tap: .cghidEventTap)
    }
    Thread.sleep(forTimeInterval: 0.65)
}

func pressAppButton(_ titles: [String]) -> Bool {
    var remaining: [AXUIElement] = [axApp]
    var visited = 0
    while !remaining.isEmpty, visited < 250 {
        let element = remaining.removeLast()
        visited += 1
        for attribute in [kAXTitleAttribute, kAXDescriptionAttribute] {
            var value: CFTypeRef?
            if AXUIElementCopyAttributeValue(element, attribute as CFString, &value) == .success,
               let title = value as? String,
               titles.contains(title.lowercased().trimmingCharacters(in: .whitespaces)),
               AXUIElementPerformAction(element, kAXPressAction as CFString) == .success {
                Thread.sleep(forTimeInterval: 0.65)
                return true
            }
        }
        var children: CFTypeRef?
        if AXUIElementCopyAttributeValue(element, kAXChildrenAttribute as CFString, &children) == .success,
           let elements = children as? [AXUIElement] {
            remaining.append(contentsOf: elements)
        }
    }
    return false
}

func joinEdits(_ current: Screen) -> Bool {
    let title = ["join edits"]
    if pressAppButton(title) { return true }
    let darkButtonLabels = CIImage(contentsOf: frame).flatMap { image in
        try? recognize(VNImageRequestHandler(ciImage: image.applyingFilter("CIColorInvert")))
    }
    guard let button = current.find(title) ?? darkButtonLabels?.find(title) else { return false }
    click(button)
    return true
}

func key(_ code: CGKeyCode, _ flags: CGEventFlags = []) {
    for pressed in [true, false] {
        let event = CGEvent(keyboardEventSource: source, virtualKey: code, keyDown: pressed)
        event?.flags = flags
        event?.post(tap: .cghidEventTap)
    }
    Thread.sleep(forTimeInterval: 0.5)
}

func typeText(_ text: String) {
    let characters = Array(text.utf16)
    for pressed in [true, false] {
        let event = CGEvent(keyboardEventSource: source, virtualKey: 0, keyDown: pressed)
        characters.withUnsafeBufferPointer { pointer in
            event?.keyboardSetUnicodeString(stringLength: pointer.count, unicodeString: pointer.baseAddress)
        }
        event?.post(tap: .cghidEventTap)
    }
}

func choosePath(_ path: String) {
    key(5, [.maskCommand, .maskShift])
    typeText(path)
    Thread.sleep(forTimeInterval: 1)
    key(36)
}

let projectLabels = ["new project", "create project", "start a project", "start new project", "create a project", "create your first project"]
let importLabels = ["import", "import media", "import files", "browse files", "choose files", "from files", "add media", "add clips"]
let exportLabels = ["export", "export video"]
let pickerLabels = ["recents", "favorites", "locations"]
let welcomeLabels = ["got it", "done", "not now"]

func newProject() -> Screen? {
    var handledWelcome = false
    var joined = false
    while Date() < deadline {
        let current = screen()
        if current.find(projectLabels) != nil { return current }
        let legalGates = ["you agree to", "by continuing, you agree", "accept the terms"]
        if legalGates.contains(where: current.contains) {
            let expectedNotice = current.contains("by joining the edits app") &&
                current.contains("privacy policy")
            guard joinApproved, expectedNotice else {
                stage("Stopped at an explicit terms acceptance screen.")
                return nil
            }
            if !joined {
                guard joinEdits(current) else {
                    stage("Reached the approved Edits notice, but could not locate Join Edits.")
                    return nil
                }
                joined = true
                stage("Selected Join Edits with the user's approval.")
            }
            Thread.sleep(forTimeInterval: 1)
            continue
        }
        let genericNotice = current.contains("privacy policy") || current.contains("welcome to edits")
        if !handledWelcome, genericNotice, let label = current.find(welcomeLabels) {
            click(label)
            handledWelcome = true
        }
        Thread.sleep(forTimeInterval: 1)
    }
    stage("The new-project screen did not appear before the sign-in deadline.")
    return nil
}

func openFixture() -> Bool {
    let pickFile = wait(25) { current in
        (current.find(["open", "import", "choose"]) != nil &&
            pickerLabels.contains(where: current.contains)) || current.find(importLabels) != nil
    }
    guard var current = pickFile else { return false }
    if !pickerLabels.contains(where: current.contains), let importer = current.find(importLabels) {
        click(importer)
        guard let dialog = wait(15, for: { visible in pickerLabels.contains(where: visible.contains) })
        else { return false }
        current = dialog
    }
    guard pickerLabels.contains(where: current.contains) else { return false }
    choosePath(fixture.path)
    let confirm = wait(10) {
        $0.find(["open", "import", "choose", "add"]) != nil &&
            pickerLabels.contains(where: $0.contains)
    }
    if let button = confirm?.find(["open", "import", "choose", "add"]) { click(button) }
    if let next = wait(5, for: { $0.find(["add clip", "add 1 clip", "add (1)", "add 1", "next"]) != nil }),
       let button = next.find(["add clip", "add 1 clip", "add (1)", "add 1", "next"]) {
        click(button)
    }
    return true
}

func savedClip() -> URL? {
    let names = (try? FileManager.default.contentsOfDirectory(at: output, includingPropertiesForKeys: [.fileSizeKey])) ?? []
    return names.first { path in
        ["mov", "mp4"].contains(path.pathExtension.lowercased()) &&
            ((try? path.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0) > 4096
    }
}

func exportFixture(_ editor: Screen) -> Bool {
    guard let export = editor.find(exportLabels) else { return false }
    click(export)
    if let options = wait(12, for: {
        $0.find(["save", "save as:", "export to file", "save video", "save to mac"]) != nil ||
            ($0.find(exportLabels) != nil && ($0.contains("resolution") || $0.contains("frame rate")))
    }) {
        if let direct = options.find(["export to file", "save video", "save to mac"]) {
            click(direct)
        } else if options.find(["save", "save as:"]) == nil,
                  let confirm = options.labels.last(where: { exportLabels.contains($0.text) }) {
            click(confirm)
        }
    }
    if let dialog = wait(35, for: {
        $0.find(["save"]) != nil && ($0.contains("save as") || $0.contains("where:"))
    }), dialog.find(["save"]) != nil {
        choosePath(output.path)
        if let save = wait(8, for: { $0.find(["save"]) != nil })?.find(["save"]) {
            click(save)
        }
    }
    let until = min(deadline, Date().addingTimeInterval(90))
    while Date() < until {
        if savedClip() != nil {
            Thread.sleep(forTimeInterval: 3)
            return true
        }
        Thread.sleep(forTimeInterval: 1)
    }
    return false
}

_ = edits.activate(options: [.activateAllWindows])
guard AXIsProcessTrusted(), CGPreflightPostEventAccess() else {
    stage("The runner did not grant GUI automation access.")
    exit(3)
}
stage("Waiting for Edits sign-in and the project screen.")
guard let home = newProject(), let project = home.find(projectLabels) else { exit(4) }
stage("Reached the signed-in Edits project screen.")
click(project)
if let empty = wait(5, for: { $0.find(["empty project", "blank project"]) != nil }),
   let choice = empty.find(["empty project", "blank project"]) {
    click(choice)
}
guard openFixture() else {
    stage("Reached the project screen, but could not open the clip picker.")
    exit(5)
}
stage("Submitted the local test clip from the file picker.")
guard let editor = wait(30, for: {
    $0.find(exportLabels) != nil && !pickerLabels.contains(where: $0.contains)
}) else {
    stage("Submitted the clip, but did not confirm that the editor had an Export control.")
    exit(6)
}
stage("Reached the Edits editor and detected its Export control.")
guard exportFixture(editor) else {
    stage("Reached the editor, but could not verify an exported file.")
    exit(7)
}
stage("Edits wrote a candidate export. The workflow will validate the file.")
