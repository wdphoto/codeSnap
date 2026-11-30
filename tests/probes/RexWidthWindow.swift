// AX geometry for ONE newly created Mac Rex workspace. Line-oriented commands from rex_width.py.
// Retain the actual window element; never operate on "window 1", send global keys, or prompt for access.
import AppKit
import ApplicationServices

func reply(_ fields: [String: Any]) {
    let json = try! JSONSerialization.data(withJSONObject: fields)
    FileHandle.standardOutput.write(json + Data([10]))
}
func attr(_ element: AXUIElement, _ key: String) -> CFTypeRef? {
    var result: CFTypeRef?
    return AXUIElementCopyAttributeValue(element, key as CFString, &result) == .success ? result : nil
}
func text(_ e: AXUIElement, _ key: String) -> String { attr(e, key) as? String ?? "" }
func flag(_ e: AXUIElement, _ key: String) -> Bool { (attr(e, key) as? NSNumber)?.boolValue == true }
func children(_ e: AXUIElement, _ key: String = "AXChildren") -> [AXUIElement] {
    attr(e, key) as? [AXUIElement] ?? []
}
func frame(_ e: AXUIElement) -> CGRect? {
    var pos = CGPoint.zero, size = CGSize.zero
    guard let p = attr(e, "AXPosition"), CFGetTypeID(p) == AXValueGetTypeID(),
          let s = attr(e, "AXSize"), CFGetTypeID(s) == AXValueGetTypeID(),
          AXValueGetValue(p as! AXValue, .cgPoint, &pos), AXValueGetValue(s as! AXValue, .cgSize, &size)
    else { return nil }
    return CGRect(origin: pos, size: size)
}

let apps = NSRunningApplication.runningApplications(withBundleIdentifier: "com.superlogical.rex")
guard CommandLine.arguments.count == 2, let marker = CommandLine.arguments.last,
      marker.hasPrefix("cs-width-"), marker.count >= 16, AXIsProcessTrusted(), apps.count == 1 else {
    reply(["error": "Requires one running local Rex.app and existing Accessibility permission."]); exit(1)
}
let app = AXUIElementCreateApplication(apps[0].processIdentifier)
AXUIElementSetMessagingTimeout(app, 1)
let before = children(app, "AXWindows"), frames = before.map(frame)
guard !before.isEmpty, !frames.contains(nil) else { reply(["error": "Cannot identify existing Rex windows."]); exit(1) }
var target: AXUIElement?, closeRequested = false
func originalsIntact() -> Bool {
    let now = children(app, "AXWindows")
    return zip(before, frames).allSatisfy { w, f in now.contains { CFEqual($0, w) } && frame(w) == f }
}
func exists(_ w: AXUIElement) -> Bool { children(app, "AXWindows").contains { CFEqual($0, w) } }

// Search only the new window's short chrome labels. Never inspect a terminal's text area.
func markerPaths(_ w: AXUIElement) -> [[AXUIElement]] {
    var todo = [[w]], matches: [[AXUIElement]] = [], visited = 0
    while let path = todo.popLast(), visited < 3500 {
        let e = path.last!, role = text(e, "AXRole"); visited += 1
        if ["AXTextArea", "AXTextField", "AXWebArea"].contains(role) { continue }
        var labels = [text(e, "AXTitle"), text(e, "AXDescription")]
        if role == "AXStaticText" { labels.append(text(e, "AXValue")) }
        if labels.contains(where: { $0.contains(marker) }) { matches.append(path) }
        if path.count < 18 { for c in children(e) { todo.append(path + [c]) } }
    }
    return matches
}
func selected(_ w: AXUIElement) -> Bool {
    if text(w, "AXTitle").contains(marker) { return true }
    return markerPaths(w).contains { p in p.contains { e in
        flag(e, "AXSelected") || (text(e, "AXRole") == "AXRadioButton" && flag(e, "AXValue"))
    } }
}
func requestClose() -> Bool {
    guard let w = target else { return false }
    if closeRequested || !exists(w) { return true }
    guard selected(w), originalsIntact(), let b = attr(w, "AXCloseButton"), CFGetTypeID(b) == AXUIElementGetTypeID()
    else { return false }
    closeRequested = AXUIElementPerformAction(b as! AXUIElement, "AXPress" as CFString) == .success
    return closeRequested  // AXPress succeeding does NOT mean the window disappeared
}

reply(["ready": true, "pid": apps[0].processIdentifier])
while let line = readLine() {
    let cmd = line.split(separator: " ")
    if cmd.first == "close" { reply(["requested": requestClose()]); continue }
    if cmd.first == "finish" {  // parent removed ONLY its own server session; verify without pressing again
        if let w = target { for _ in 0..<50 { if !exists(w) { break }; Thread.sleep(forTimeInterval: 0.1) } }
        reply(["closed": target.map { !exists($0) } ?? false, "originalsIntact": originalsIntact()]); exit(0)
    }
    if cmd.first == "claim" {
        let now = children(app, "AXWindows"), fresh = now.filter { w in !before.contains { CFEqual($0, w) } }
        if target == nil && fresh.count == 1 && now.count == before.count + 1 && originalsIntact(),
           text(fresh[0], "AXSubrole") == "AXStandardWindow" { target = fresh[0] }
        reply(["claimed": target != nil]); continue
    }
    guard let w = target, exists(w), originalsIntact(), let box = frame(w) else {
        reply(["error": "Window identity/geometry changed outside the probe; stopped."]); continue
    }
    if cmd.first == "select" && !selected(w) {
        let matches = markerPaths(w).compactMap { p in p.reversed().first { text($0, "AXRole") == "AXRadioButton" } }
        guard let radio = matches.first, matches.allSatisfy({ CFEqual($0, radio) }),
              AXUIElementPerformAction(radio, "AXPress" as CFString) == .success else {
            reply(["error": "Cannot select the unique disposable session in the new Rex window."]); continue
        }
        reply(["pressed": true]); continue
    }
    let ours = selected(w)
    if cmd.first == "size" || cmd.first == "select" {
        reply(["selected": ours, "width": Int(box.width), "height": Int(box.height)]); continue
    }
    guard ours, cmd.count == 2, cmd[0] == "width", let width = Int(cmd[1]), (420...1600).contains(width) else {
        reply(["error": "Refusing to resize: target is not the probe session or width is out of range."]); continue
    }
    var size = CGSize(width: CGFloat(width), height: box.height)
    let result = AXUIElementSetAttributeValue(w, "AXSize" as CFString, AXValueCreate(.cgSize, &size)!)
    if result == .success { reply(["ok": true]) } else { reply(["error": "Native size request failed: \(result.rawValue)"]) }
}
_ = requestClose()  // on parent EOF, never guess a target or accept a dialog
