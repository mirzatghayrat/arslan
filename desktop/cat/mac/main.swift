import Cocoa
import JavaScriptCore
import WebKit

// The cat on the desktop. Reads: where the pointer is, where windows are (never their titles or contents), how long ago a
// key or the mouse was last used (never which key), whether the button is down, which desktop is in front, and light or
// dark mode. Sends nothing anywhere, writes only its own settings.
//
// On its own it has a menu-bar item. With --embedded another app owns it: one JSON line on stdin per change,
//   {"on":true,"coat":"icon","note":"You've been at it for {m} min"}
// "on":false walks him off the screen and quits; the end of stdin quits at once.
final class Pane: NSPanel {
  override var canBecomeKey: Bool { false }
  override var canBecomeMain: Bool { false }
}
final class App: NSObject, NSApplicationDelegate, WKNavigationDelegate {
  var pane: Pane!, web: WKWebView!, item: NSStatusItem!, timer: Timer?, over = false, down = false, work = 0.0, ready = false,
    last = CACurrentMediaTime(), began = CACurrentMediaTime()
  let box = UserDefaults.standard, embedded = CommandLine.arguments.contains("--embedded")
  // ---- screens: he is on one of them at a time. Carry him over the edge, or go and work on the other one and he follows ----
  var scr = CGMainDisplayID(), grip = false, going: (to: CGDirectDisplayID, dir: String, call: NSPoint?, at: Double)?, elsewhere = 0.0,
    patience = Double.random(in: 10...22)
  func num(_ s: NSScreen) -> CGDirectDisplayID { (s.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber)?.uint32Value ?? 0 }
  func screen(_ id: CGDirectDisplayID) -> NSScreen? { NSScreen.screens.first { num($0) == id } }
  /// nil while macOS reports no display at all; then he keeps the frame he had
  var screen: NSScreen? { screen(scr) ?? NSScreen.screens.first }
  var frame: NSRect { screen?.frame ?? pane?.frame ?? .zero }
  var zero: CGFloat { NSScreen.screens.first?.frame.maxY ?? 0 }
  func under(_ m: NSPoint) -> NSScreen? { NSScreen.screens.first { NSMouseInRect(m, $0.frame, false) } }
  /// which way the other screen lies, and the part of the shared edge he can walk through, in his own coordinates
  func way(_ s: NSScreen) -> (String, Double, Double) {
    let a = frame
    let b = s.frame
    let ox = min(a.maxX, b.maxX) - max(a.minX, b.minX)
    let oy = min(a.maxY, b.maxY) - max(a.minY, b.minY)
    if ox > oy {
      let x0 = max(a.minX, b.minX) - a.minX
      let x1 = min(a.maxX, b.maxX) - a.minX
      return (b.midY > a.midY ? "U" : "D", x1 > x0 ? x0 : 0, x1 > x0 ? x1 : a.width)
    }
    let y0 = a.maxY - min(a.maxY, b.maxY)
    let y1 = a.maxY - max(a.minY, b.minY)
    return (b.midX > a.midX ? "R" : "L", y1 > y0 ? y0 : 0, y1 > y0 ? y1 : a.height)
  }
  func place(_ s: NSScreen) {
    scr = num(s)
    elsewhere = 0
    patience = .random(in: 10...22)
    pane.setFrame(s.frame, display: true)
    home = desktop()
  }
  /// he hangs from the arrow, and the arrow is over there now
  func carry(_ s: NSScreen) {
    let a = frame
    pane.alphaValue = 0
    place(s)
    let b = frame
    if talk {
      print("carried to", scr, pane.isOnActiveSpace)
      fflush(stdout)
    }
    js("L.carry(\(a.minX - b.minX),\(b.maxY - a.maxY),\(b.width),\(b.height))")
    DispatchQueue.main.asyncAfter(deadline: .now() + 0.05) { self.pane.alphaValue = 1 }
  }
  func leave(_ s: NSScreen, _ call: NSPoint? = nil) {
    let w = way(s)
    going = (num(s), w.0, call, CACurrentMediaTime())
    js("L.do('gone','\(w.0)',\(w.1),\(w.2),\(call == nil ? 0 : 1))")
    if talk {
      print("leaves", w)
      fflush(stdout)
    }
  }
  /// he is out of sight here: the same step, on the other side of the edge
  func enter() {
    guard let g = going else { return }
    going = nil
    guard let s = screen(g.to) else {
      js("L.do('arrive',-1,L.y)")
      return
    }
    let a = frame
    pane.alphaValue = 0
    place(s)
    let b = frame
    let to = ["U": "D", "D": "U", "L": "R", "R": "L"][g.dir]!
    let c = g.call.map { "{x:\($0.x - b.minX),y:\(b.maxY - $0.y)}" } ?? "null"
    js("hideNow();L.over_(\(a.minX - b.minX),\(b.maxY - a.maxY),\(b.width),\(b.height),'\(to)',\(c))")
    DispatchQueue.main.asyncAfter(deadline: .now() + 0.12) { self.pane.alphaValue = 1 }
    if talk {
      print("enters", scr, to, pane.isOnActiveSpace)
      fflush(stdout)
    }
  }
  func watch(_ r: Int, _ dt: Double) {
    grip = r & 2 != 0
    let m = NSEvent.mouseLocation
    let s = under(m)
    if let g = going {
      if r & 4 != 0 { enter() } else if CACurrentMediaTime() - g.at > 16 { going = nil }
      return
    }
    guard on, let s = s, num(s) != scr else {
      elsewhere = 0
      return
    }
    if grip {
      carry(s)
      return
    }
    if r & 32 != 0 {
      leave(s, m)
      return
    }
    elsewhere += dt
    if r & 8 != 0, elsewhere > patience + (r & 16 != 0 ? 60 : 0) { leave(s) }
  }
  func applicationDidFinishLaunching(_ a: Notification) {
    if let s = under(NSEvent.mouseLocation) { scr = num(s) }
    pane = Pane(contentRect: frame, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
    pane.isOpaque = false
    pane.backgroundColor = .clear
    pane.hasShadow = false
    pane.level = .floating
    pane.ignoresMouseEvents = true
    pane.collectionBehavior = stay
    pane.hidesOnDeactivate = false
    pane.isReleasedWhenClosed = false
    web = WKWebView(frame: NSRect(origin: .zero, size: frame.size), configuration: fast())
    if web.responds(to: NSSelectorFromString("_setDrawsBackground:")) { web.setValue(false, forKey: "drawsBackground") }
    web.navigationDelegate = self
    web.autoresizingMask = [.width, .height]
    pane.contentView = web
    web.loadHTMLString(try! String(contentsOf: Bundle.main.url(forResource: "desk", withExtension: "html")!, encoding: .utf8), baseURL: nil)
    pane.orderFrontRegardless()
    sentry()
    DispatchQueue.main.asyncAfter(deadline: .now() + 30) { if !self.ready { exit(1) } }  // a page that never came up
    if embedded { obey() } else { menu() }
    home = desktop()
    NSWorkspace.shared.notificationCenter.addObserver(
      self, selector: #selector(moved), name: NSWorkspace.activeSpaceDidChangeNotification, object: nil)
    let left: NSEvent.EventTypeMask = [.leftMouseDown, .leftMouseDragged, .leftMouseUp]
    let others: NSEvent.EventTypeMask = [
      .rightMouseDown, .rightMouseDragged, .rightMouseUp, .otherMouseDown, .otherMouseDragged, .otherMouseUp,
    ]
    NSEvent.addLocalMonitorForEvents(matching: left.union(others)) { e in
      if others.contains(.init(type: e.type)) { return nil }  // the page's own menu offers Reload, which would empty it
      let p = self.point()
      switch e.type {
      case .leftMouseDown:
        self.down = true
        self.js("L.press(\(p.x),\(p.y))")
      case .leftMouseDragged: self.js("L.pointer(\(p.x),\(p.y));L.drag(\(p.x),\(p.y))")
      default:
        self.down = false
        self.js("L.release()")
      }
      return nil
    }
    DistributedNotificationCenter.default().addObserver(
      self, selector: #selector(theme), name: .init("AppleInterfaceThemeChangedNotification"), object: nil)
    NotificationCenter.default.addObserver(self, selector: #selector(screens), name: NSApplication.didChangeScreenParametersNotification, object: nil)
    let w = NSWorkspace.shared.notificationCenter
    w.addObserver(self, selector: #selector(dark), name: NSWorkspace.screensDidSleepNotification, object: nil)
    // the last two in case macOS does not send the first, after a change of user for instance
    for n in [NSWorkspace.screensDidWakeNotification, NSWorkspace.didWakeNotification, NSWorkspace.sessionDidBecomeActiveNotification] {
      w.addObserver(self, selector: #selector(light), name: n, object: nil)
    }
  }
  /// as many pictures a second as the screen can show, not the sixty a web page is held to
  func fast() -> WKWebViewConfiguration {
    let c = WKWebViewConfiguration()
    c.websiteDataStore = .nonPersistent()  // the page keeps nothing, so WebKit makes no folder for it
    let all = NSSelectorFromString("_features")
    let set = NSSelectorFromString("_setEnabled:forFeature:")
    guard WKPreferences.responds(to: all), c.preferences.responds(to: set),
      let l = (WKPreferences.self as AnyObject).perform(all)?.takeUnretainedValue() as? [NSObject],
      let f = l.first(where: { $0.responds(to: NSSelectorFromString("key")) && ($0.value(forKey: "key") as? String) == "PreferPageRenderingUpdatesNear60FPSEnabled" })
    else { return c }
    typealias F = @convention(c) (NSObject, Selector, Bool, NSObject) -> Void
    unsafeBitCast(c.preferences.method(for: set), to: F.self)(c.preferences, set, false, f)
    return c
  }
  @objc func screens() {
    going = nil
    guard let first = NSScreen.screens.first else { return }
    let lost = screen(scr) == nil
    if lost { place(first) } else { pane.setFrame(frame, display: true) }
    js("host.W=\(frame.width);host.H=\(frame.height)")
    if lost && on { arrive(-1) }
  }
  func js(_ s: String, _ f: ((Any?) -> Void)? = nil) { if ready { web.evaluateJavaScript(s) { r, _ in f?(r) } } }
  func point() -> NSPoint {
    let m = NSEvent.mouseLocation
    return NSPoint(x: m.x - frame.minX, y: frame.maxY - m.y)
  }
  func webView(_ w: WKWebView, didFinish _: WKNavigation!) {
    guard !ready else { return }
    ready = true
    theme()
    if !box.bool(forKey: "seen") {
      box.set(true, forKey: "seen")
      js("L.eager=5")
    }
    js("set('style','\(coatNow)')")
    js("set('eyes','\(eyesNow)')")
    say(words["note"]!)
    recall()
    if !asleep { pace(true) }
  }
  /// the same watch over this program: if its own main thread stops, he would keep the mouse, so he ends
  func sentry() {
    Thread.detachNewThread {
      while true {
        let s = DispatchSemaphore(value: 0)
        DispatchQueue.main.async { s.signal() }
        if s.wait(timeout: .now() + 8) == .timedOut { exit(1) }
        sleep(3)
      }
    }
  }
  /// how well he knows you, and where he likes to sleep. Saved text never runs as code: only its numbers go to the page
  struct Keepsake: Decodable { var trust: Double, den: [Double]? }
  func recall() {
    guard let t = box.string(forKey: "keepsake"), let k = try? JSONDecoder().decode(Keepsake.self, from: Data(t.utf8)) else { return }
    let one = { (v: Double) in min(1, max(0, v)) }
    let den = k.den.flatMap { $0.count == 2 ? "[\(one($0[0])),\(one($0[1]))]" : nil } ?? "null"
    js("L.recall({trust:\(one(k.trust)),den:\(den)})")
  }

  // ---- how often the page is asked: sixty times a second while the pointer is in use or he is carried, else ten ----
  var quick = false, asleep = false, slept = Date(), saved = CACurrentMediaTime(), looked = 0.0
  func pace(_ q: Bool) {
    if timer != nil && q == quick { return }
    quick = q
    timer?.invalidate()
    let t = Timer(timeInterval: q ? 1 / 60 : 1 / 10, repeats: true) { _ in self.beat() }
    t.tolerance = q ? 0 : 0.02
    RunLoop.main.add(t, forMode: .common)
    timer = t
  }
  /// the displays sleep: nobody can see him, so he stops, and goes on from there when they wake
  @objc func dark() {
    guard !asleep else { return }
    asleep = true
    slept = Date()
    timer?.invalidate()
    timer = nil
    letGo()
    js("rest(true)")
  }
  @objc func light() {
    guard asleep else { return }
    asleep = false
    if Date().timeIntervalSince(slept) > 300 { work = 0 }
    last = CACurrentMediaTime()
    mute = 0
    js("rest(false)")
    if ready { pace(true) }
  }

  // ---- when the page does not answer: the mouse goes back at once, and after a while he starts afresh ----
  var mute = 0.0
  func letGo() {
    over = false
    down = false
    pane.ignoresMouseEvents = true
  }
  /// The page hangs, its process ended, or it can no longer draw. The app that owns him starts him again; on his own he does
  /// it himself, unless he had only just started, so that a Mac that cannot show him is not asked for ever.
  func afresh() {
    letGo()
    timer?.invalidate()
    if embedded || CACurrentMediaTime() - began < 60 { exit(1) }
    let c = NSWorkspace.OpenConfiguration()
    c.createsNewApplicationInstance = true
    c.activates = false
    NSWorkspace.shared.openApplication(at: Bundle.main.bundleURL, configuration: c) { _, _ in exit(1) }
  }
  func webViewWebContentProcessDidTerminate(_ w: WKWebView) { afresh() }
  @objc func theme() {
    let d = UserDefaults.standard.string(forKey: "AppleInterfaceStyle") == "Dark"
    js("set('theme','\(d ? "dark" : "light")')")
  }
  func idle(_ t: CGEventType) -> Double { CGEventSource.secondsSinceLastEventType(.combinedSessionState, eventType: t) }
  func beat() {
    let p = point()
    let now = CACurrentMediaTime()
    let dt = min(1, now - last)
    last = now
    if now - saved > 60 {
      saved = now
      js("L.keepsake()") { if let k = $0 as? String { self.box.set(k, forKey: "keepsake") } }
    }
    let key = idle(.keyDown)
    let hand = min(idle(.mouseMoved), idle(.leftMouseDragged), idle(.leftMouseDown))
    let any = min(key, hand, idle(.scrollWheel))
    if any < 60 { work += dt } else if any > 300 { work = 0 }
    pace(hand < 1 || grip || down)
    if let c = come, now > c { arrive(home < desktop() ? -1 : 1) }
    guard on, screen != nil, pane.isOnActiveSpace else {
      letGo()  // the count of silence stays as it is: only an answer clears it
      return
    }
    // time without an answer, counted in beats: a pause of the whole program is not the page's silence
    mute += dt
    if mute > 5 {
      afresh()
      return
    }
    if mute > 0.5 { letGo() }
    var w = ""
    if now - looked > (quick ? 0.09 : 0.45) {  // windows move when the pointer does; the rest can wait half a second
      looked = now
      let e = edges()
      w = ",h:\(frame.maxY - (screen?.visibleFrame.minY ?? 0)),w:[\(e.0)],r:[\(e.1)]"
    }
    js(
      "sense({x:\(p.x),y:\(p.y),cl:\(idle(.leftMouseDown)),dn:\(CGEventSource.buttonState(.combinedSessionState, button: .left) ? 1 : 0),key:\(key),idle:\(any),work:\(work)\(w)})"
    ) { r in
      guard let v = r as? Int else { return }  // an error, or he cannot draw any more: no answer
      self.mute = 0
      guard self.on, !self.asleep else { return }
      let o = v & 1 == 1 || self.down
      self.watch(v, dt)
      if o != self.over {
        self.over = o
        self.pane.ignoresMouseEvents = !o
      }
    }
  }
  /// the top edges of ordinary windows, only the parts no other window covers, and the floor
  func edges() -> (String, String) {
    let v = screen?.visibleFrame ?? frame
    let dx = -frame.minX
    let dy = frame.maxY - zero
    let floor = frame.maxY - v.minY - 2
    let top = frame.maxY - v.maxY
    var out = ["[0,0,\(frame.width),\(floor)]"]
    var above: [CGRect] = []
    var all: [String] = []
    for i in (CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]]) ?? [] {
      guard (i[kCGWindowLayer as String] as? Int) == 0, (i[kCGWindowAlpha as String] as? Double ?? 1) > 0.5,
        let b = i[kCGWindowBounds as String] as? NSDictionary, let r = CGRect(dictionaryRepresentation: b)?.offsetBy(dx: dx, dy: dy), r.width > 40,
        r.height > 40
      else { continue }
      all.append("[\(Int(r.minX)),\(Int(r.minY)),\(Int(r.maxX)),\(Int(r.maxY))]")
      guard r.width > 200, r.height > 90 else { continue }
      if r.maxX > 60 && r.minX < frame.width - 60 && r.minY > top + 100 && r.minY < floor - 40 {
        var free = [(r.minX + 8, r.maxX - 8)]
        for a in above where a.minY < r.minY + 2 && a.maxY > r.minY - 6 {
          free = free.flatMap { s in [(s.0, min(s.1, a.minX)), (max(s.0, a.maxX), s.1)].filter { $0.1 - $0.0 > 90 } }
        }
        free = free.map { (max(0, $0.0), min(frame.width, $0.1)) }.filter { $0.1 - $0.0 > 90 }
        if let s = free.max(by: { $0.1 - $0.0 < $1.1 - $1.0 }) {
          out.append("[\(i[kCGWindowNumber as String] as? Int ?? 0),\(max(0, s.0)),\(min(frame.width, s.1)),\(r.minY + 1)]")
        }
      }
      above.append(r)
    }
    return (out.joined(separator: ","), all.joined(separator: ","))
  }
  func menu() {
    item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
    item.button?.image = NSImage(systemSymbolName: "cat.fill", accessibilityDescription: "Comma")
    let m = NSMenu()
    let s = NSMenuItem(title: words["cat"]!, action: #selector(flip(_:)), keyEquivalent: "")
    s.target = self
    s.state = .on
    m.addItem(s)
    m.addItem(.separator())
    for (t, v) in coats.map({ (words[$0]!, $0) }) {
      let i = NSMenuItem(title: t, action: #selector(coat(_:)), keyEquivalent: "")
      i.target = self
      i.representedObject = v
      i.state = (coatNow) == v ? .on : .off
      m.addItem(i)
    }
    let e = NSMenuItem(title: words["eyes"]!, action: nil, keyEquivalent: "")
    let em = NSMenu()
    e.submenu = em
    m.addItem(e)
    for (t, v) in [(words["whiteEyes"]!, "white"), (words["goldEyes"]!, "gold")] {
      let i = NSMenuItem(title: t, action: #selector(eyes(_:)), keyEquivalent: "")
      i.target = self
      i.representedObject = v
      i.state = eyesNow == v ? .on : .off
      em.addItem(i)
    }
    m.addItem(.separator())
    m.addItem(NSMenuItem(title: words["quit"]!, action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q"))
    item.menu = m
  }
  @objc func coat(_ i: NSMenuItem) {
    let v = i.representedObject as! String
    i.menu?.items.filter { $0.representedObject != nil }.forEach { $0.state = $0 === i ? .on : .off }
    box.set(v, forKey: "coat")
    js("set('style','\(v)')")
  }
  @objc func eyes(_ i: NSMenuItem) {
    let v = i.representedObject as! String
    i.menu?.items.forEach { $0.state = $0 === i ? .on : .off }
    box.set(v, forKey: "eyes")
    js("set('eyes','\(v)')")
  }
  @objc func flip(_ i: NSMenuItem) {
    i.state = on ? .off : .on
    show(!on)
  }
  func show(_ v: Bool) {
    guard v != on else { return }
    on = v
    if on {
      arrive(-1)
      return
    }
    come = nil
    going = nil
    letGo()
    js("L.do('gone')")
    DispatchQueue.main.asyncAfter(deadline: .now() + 6) { if !self.on { if self.embedded { NSApp.terminate(nil) } else { self.pane.orderOut(nil) } } }
  }

  // ---- owned by another app: what it says on stdin ----
  struct Order: Decodable { var on: Bool, coat: String?, note: String? }
  let coats = ["icon", "ink", "gold"]
  func known(_ k: String, _ l: [String]) -> String { box.string(forKey: k).flatMap { l.contains($0) ? $0 : nil } ?? l[0] }
  var coatNow: String { known("coat", coats) }
  var eyesNow: String { known("eyes", ["white", "gold"]) }
  /// the words of the note, as a string the page can read whatever is in it
  func say(_ t: String) { if let d = try? JSONEncoder().encode([t]), let a = String(data: d, encoding: .utf8) { js("set('note',\(a)[0])") } }
  func obey() {
    Thread.detachNewThread {
      while let l = readLine() { if let o = try? JSONDecoder().decode(Order.self, from: Data(l.utf8)) { DispatchQueue.main.async { self.take(o) } } }
      DispatchQueue.main.async { NSApp.terminate(nil) }
      sleep(2)
      exit(0)  // the main thread is stuck: he must not outlive the app that owns him
    }
  }
  func take(_ o: Order) {
    if let c = o.coat, coats.contains(c) {
      box.set(c, forKey: "coat")
      js("set('style','\(c)')")
    }
    if let n = o.note {
      words["note"] = n
      say(n)
    }
    show(o.on)
  }

  // ---- desktops: he lives on one of them. Leave, and he stays; after a while he walks in from that side ----
  var on = true, come: Double?, home = 0
  let calls: (() -> Int32, (Int32) -> Unmanaged<CFArray>?)? = {
    guard let h = dlopen("/System/Library/PrivateFrameworks/SkyLight.framework/SkyLight", RTLD_LAZY), let a = dlsym(h, "SLSMainConnectionID"),
      let b = dlsym(h, "SLSCopyManagedDisplaySpaces")
    else { return nil }
    typealias A = @convention(c) () -> Int32
    typealias B = @convention(c) (Int32) -> Unmanaged<CFArray>?
    let f = unsafeBitCast(a, to: A.self)
    let g = unsafeBitCast(b, to: B.self)
    return ({ f() }, { g($0) })
  }()
  /// which desktop is in front, counted from the left; only the order is read
  var uuid: String { CGDisplayCreateUUIDFromDisplayID(scr).map { CFUUIDCreateString(nil, $0.takeRetainedValue()) as String } ?? "" }
  func desktop() -> Int {
    guard let c = calls, let l = c.1(c.0())?.takeRetainedValue() as? [[String: Any]],
      let d = l.first(where: { ($0["Display Identifier"] as? String) == uuid }) ?? l.first,
      let now = (d["Current Space"] as? [String: Any])?["ManagedSpaceID"] as? Int, let all = d["Spaces"] as? [[String: Any]]
    else { return 0 }
    return all.firstIndex { ($0["ManagedSpaceID"] as? Int) == now } ?? 0
  }
  @objc func moved() {
    DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) {
      if self.pane.isOnActiveSpace {
        self.home = self.desktop()
        self.come = nil
      } else if self.on {
        self.come = CACurrentMediaTime() + .random(in: 4...9)
      }
      if self.talk {
        print("desktop", self.desktop(), "his", self.home, "here", self.pane.isOnActiveSpace)
        fflush(stdout)
      }
    }
  }
  func arrive(_ side: Int) {
    home = desktop()
    come = nil
    going = nil
    over = false
    pane.ignoresMouseEvents = true
    pane.alphaValue = 0
    pane.collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary, .ignoresCycle]
    pane.orderOut(nil)
    pane.orderFrontRegardless()
    js("hideNow();L.do('arrive',\(side),L.y)")
    DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) {
      self.pane.alphaValue = 1
      self.pane.collectionBehavior = self.stay
    }
    if talk {
      print("arrive from", side)
      fflush(stdout)
    }
  }
  let stay: NSWindow.CollectionBehavior = [.managed, .fullScreenAuxiliary, .ignoresCycle]
  var talk = false
}
var words = [
  "cat": "Show the cat", "icon": "Black", "ink": "Ink with gold", "gold": "Gold with ink", "eyes": "Eyes (black coat)",
  "whiteEyes": "Black and white",
  "goldEyes": "Gold", "quit": "Quit", "note": "You've been at it for {m} min",
]
if Locale.preferredLanguages.first?.hasPrefix("zh") == true {
  // swift-format-ignore
  words = ["cat": "小猫", "icon": "图标黑", "ink": "墨底金纹", "gold": "金底墨纹", "eyes": "眼睛（图标黑）", "whiteEyes": "黑白眼", "goldEyes": "金眼", "quit": "退出", "note": "连着 {m} 分钟了"]  // lang-check: allow
}
let app = NSApplication.shared
let d = App()
if CommandLine.arguments.contains("--selftest") {  // the page is in the bundle and its script parses; needs no screen
  guard let u = Bundle.main.url(forResource: "desk", withExtension: "html"), let h = try? String(contentsOf: u, encoding: .utf8),
    let a = h.range(of: "<script>"), let b = h.range(of: "</script>", options: .backwards), let c = JSContext()
  else {
    print("no page")
    exit(1)
  }
  c.setObject(String(h[a.upperBound..<b.lowerBound]), forKeyedSubscript: "code" as NSString)
  c.evaluateScript("new Function(code)")
  if let e = c.exception {
    print("the page does not parse: \(e)")
    exit(1)
  }
  print("ok")
  exit(0)
}
app.delegate = d
app.setActivationPolicy(.accessory)
if let i = CommandLine.arguments.firstIndex(of: "--check"), CommandLine.arguments.count > i + 2 {  // --check <folder> <seconds>: pictures of the cat's own layer only, and what he is doing
  d.talk = true
  let dir = CommandLine.arguments[i + 1]
  let secs = Double(CommandLine.arguments[i + 2])!
  var k = 0
  Timer.scheduledTimer(withTimeInterval: 1.5, repeats: true) { _ in
    k += 1
    let j = k
    d.web.takeSnapshot(with: nil) { im, _ in
      if let t = im?.tiffRepresentation, let r = NSBitmapImageRep(data: t) {
        try? r.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: "\(dir)/\(j).png"))
      }
    }
    d.js("JSON.stringify([L.name,cat.mode,cat.style,Math.round(L.x),Math.round(L.y),noteText])") {
      print($0 ?? "-")
      fflush(stdout)
    }
    if Double(k) * 1.5 >= secs { app.terminate(nil) }
  }
}
app.run()
