import AppKit
import CryptoKit
import UniformTypeIdentifiers
import WebKit

struct Runtime: Decodable {
    let url, sha256, name, version: String
}
struct SetupError: LocalizedError {
    let message: String
    init(_ text: String) { message = text }
    var errorDescription: String? { message }
}

final class Bootstrap {
    let resources: URL
    let support: URL
    let files = FileManager.default
    let lock = NSLock()
    var child: Process?
    var closed = false
    init() {
        resources = Bundle.main.resourceURL!
        if let directory = ProcessInfo.processInfo.environment["SHENGJIAN_HOME"], directory.hasPrefix("/") {
            support = URL(fileURLWithPath: directory, isDirectory: true)
        } else {
            support = files.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("Shengjian", isDirectory: true)
        }
    }
    func cancel() {
        lock.lock()
        closed = true
        if let child, child.isRunning { child.terminate() }
        lock.unlock()
    }
    func run(_ binary: String, _ args: [String]) throws -> Bool {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: binary)
        p.arguments = args
        p.standardInput = FileHandle.nullDevice
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        lock.lock()
        if closed { lock.unlock(); throw SetupError("操作已取消。") }
        child = p
        do { try p.run() } catch { lock.unlock(); throw error }
        lock.unlock()
        p.waitUntilExit()
        return p.terminationStatus == 0
    }
    func matches(_ file: URL, _ expected: String) -> Bool {
        guard let data = try? Data(contentsOf: file) else { return false }
        return SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined() == expected
    }
    func prepare(_ say: @escaping (String) -> Void) throws -> URL {
        let data = try Data(contentsOf: resources.appendingPathComponent("Runtime.json"))
        guard let spec = try JSONDecoder().decode([String: Runtime].self, from: data)["mac"] else {
            throw SetupError("没有找到 macOS 运行配置。请重新下载声笺。")
        }
        let base = support.appendingPathComponent("Core-" + spec.version)
        let python = base.appendingPathComponent("python/bin/python3")
        if files.isExecutableFile(atPath: python.path) { return python }
        try files.createDirectory(at: support, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let staging = support.appendingPathComponent(".install-\(UUID().uuidString)")
        try files.createDirectory(at: staging, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        defer { try? files.removeItem(at: staging) }
        let archive = staging.appendingPathComponent("python.tar.gz")
        let local = support.appendingPathComponent(spec.name)
        if files.fileExists(atPath: local.path) {
            try files.copyItem(at: local, to: archive)
        } else {
            say("首次启动，正在从 GitHub 下载运行环境（约 23 MB）…")
            var obtained = false
            for attempt in 0..<3 {
                if attempt > 0 {
                    say("下载未完成，正在重试（第 " + String(attempt+1) + " 次）…")
                    try? files.removeItem(at: archive)
                }
                let fetched = try run("/usr/bin/curl", ["--disable", "--proto", "=https", "--proto-redir", "=https",
                    "--fail", "--silent", "--location", "--connect-timeout", "24",
                    "--speed-limit", "512", "--speed-time", "60", "--output", archive.path, spec.url])
                if fetched && matches(archive, spec.sha256) { obtained = true; break }
            }
            if !obtained {
                throw SetupError("无法下载或校验运行环境。请检查网络，或将 \(spec.name) 放到 ~/Library/Application Support/Shengjian 后重新打开。")
            }
        }
        say("正在验证和安装本机运行环境…")
        guard matches(archive, spec.sha256) else { throw SetupError("运行环境校验不符，已停止。请检查下载的文件。") }
        let out = staging.appendingPathComponent("core")
        try files.createDirectory(at: out, withIntermediateDirectories: false)
        guard try run("/usr/bin/tar", ["-xzf", archive.path, "-C", out.path]),
              files.isExecutableFile(atPath: out.appendingPathComponent("python/bin/python3").path) else {
            throw SetupError("无法展开运行环境。请检查磁盘空间和写入权限。")
        }
        do { try files.moveItem(at: out, to: base) }
        catch { if !files.isExecutableFile(atPath: python.path) { throw error } }
        return python
    }
}

@main
final class Studio: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    let smoke = CommandLine.arguments.contains("--self-test")
    let boot = Bootstrap()
    var window: NSWindow!
    var browser: WKWebView!
    var label: NSTextField!
    var endpoint: URL!
    var token: String!
    var service: Process?
    let control = Pipe()
    var terminating = false
    var failed = false

    static func main() {
        let app = NSApplication.shared
        let owner = Studio()
        app.setActivationPolicy(owner.smoke ? .prohibited : .regular)
        app.delegate = owner
        withExtendedLifetime(owner) { app.run() }
    }
    func menu() {
        let top = NSMenu()
        func group(_ name: String) -> NSMenu {
            let menu = NSMenu(title: name)
            let item = NSMenuItem()
            top.addItem(item)
            item.submenu = menu
            return menu
        }
        let app = group("声笺")
        app.addItem(withTitle: "关于声笺", action: #selector(NSApp.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        app.addItem(.separator())
        app.addItem(withTitle: "隐藏声笺", action: #selector(NSApp.hide(_:)), keyEquivalent: "h")
        app.addItem(withTitle: "退出声笺", action: #selector(NSApp.terminate(_:)), keyEquivalent: "q")
        let edit = group("编辑")
        edit.addItem(withTitle: "撤销", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "重做", action: Selector(("redo:")), keyEquivalent: "Z")
        edit.addItem(.separator())
        edit.addItem(withTitle: "剪切", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "复制", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "粘贴", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        let win = group("窗口")
        win.addItem(withTitle: "最小化", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        win.addItem(withTitle: "关闭", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        NSApp.mainMenu = top
    }
    func applicationDidFinishLaunching(_ n: Notification) {
        menu()
        window = NSWindow(contentRect: NSMakeRect(0, 0, 1010, 750), styleMask: [.titled, .closable, .resizable, .miniaturizable], backing: .buffered, defer: false)
        window.title = "声笺 Studio"
        window.isReleasedWhenClosed = false
        window.contentMinSize = NSSize(width: 776, height: 595)
        window.center()
        if !smoke { window.setFrameAutosaveName("ShengjianStudio") }
        let host = window.contentView!
        let setup = WKWebViewConfiguration()
        setup.websiteDataStore = .nonPersistent()
        setup.userContentController.add(self, name: "saveAudio")
        browser = WKWebView(frame: host.bounds, configuration: setup)
        browser.autoresizingMask = [.width,.height]
        browser.navigationDelegate = self
        browser.uiDelegate = self
        browser.allowsBackForwardNavigationGestures = false
        browser.isHidden = true
        host.addSubview(browser)
        label = NSTextField(labelWithString: "正在启动声笺…")
        label.alignment = .center
        label.font = .systemFont(ofSize: 16)
        label.textColor = .secondaryLabelColor
        label.translatesAutoresizingMaskIntoConstraints = false
        host.addSubview(label)
        NSLayoutConstraint.activate([label.centerXAnchor.constraint(equalTo: host.centerXAnchor), label.centerYAnchor.constraint(equalTo: host.centerYAnchor)])
        if !smoke {
            window.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
        }
        DispatchQueue.global(qos: .userInitiated).async { [self] in
            do {
                let python = try boot.prepare { msg in
                    DispatchQueue.main.async { self.label.stringValue = msg }
                }
                DispatchQueue.main.async { self.launch(python) }
            } catch {
                let description = error.localizedDescription
                DispatchQueue.main.async { self.problem(description) }
            }
        }
    }
    func launch(_ python: URL) {
        guard !terminating else { return }
        let task = Process(), output = Pipe()
        service = task
        task.executableURL = python
        task.arguments = ["-IBu",boot.resources.appendingPathComponent("App/serve.py").path,"--parent-pipe"]
        task.currentDirectoryURL = boot.support
        task.standardInput = control
        task.standardOutput = output
        task.standardError = FileHandle.nullDevice
        task.terminationHandler = { [weak self] _ in
            DispatchQueue.main.async { self?.problem("本机朗读服务已退出。请重新打开声笺。") }
        }
        do { try task.run() }
        catch { return problem("无法启动本机运行环境。请检查应用是否完整。") }
        DispatchQueue.global().async { [self] in
            var data = Data()
            let pipe = output.fileHandleForReading
            while data.count < 256, !data.contains(10) {
                let more = pipe.availableData
                if more.isEmpty { break }
                data.append(more)
            }
            let line = String(decoding: data,as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
            DispatchQueue.main.async {
                guard let url = URL(string: line), url.scheme == "http", url.host == "127.0.0.1",
                      url.port != nil, url.path == "/", let cap = url.fragment, cap.range(of: "^[a-f0-9]{64}$", options: .regularExpression) != nil
                else { return self.problem("启动本机界面失败。请重新打开声笺。") }
                self.endpoint = url
                self.token = cap
                self.browser.load(URLRequest(url: url))
            }
        }
    }
    func problem(_ message: String) {
        if terminating || failed { return }
        failed = true
        if smoke { fputs("FAIL \(message)\n", stderr); stop(); exit(1) }
        let a = NSAlert()
        a.messageText = "声笺没有启动"
        a.informativeText = message
        a.runModal()
        NSApp.terminate(nil)
    }
    func stop() {
        if terminating { return }
        terminating = true
        boot.cancel()
        try? control.fileHandleForWriting.close()
        browser?.configuration.userContentController.removeScriptMessageHandler(forName: "saveAudio")
    }
    func applicationWillTerminate(_ n: Notification) { stop() }
    func applicationShouldTerminateAfterLastWindowClosed(_ app: NSApplication) -> Bool { true }
    func trusted(_ url: URL?) -> Bool {
        guard let u = url, let e = endpoint else { return false }
        return u.scheme == e.scheme && u.host == e.host && u.port == e.port && u.path == "/" && u.user == nil
    }
    func webView(_ v: WKWebView, decidePolicyFor a: WKNavigationAction, decisionHandler finish: @escaping (WKNavigationActionPolicy) -> Void) {
        finish(a.targetFrame?.isMainFrame == true && trusted(a.request.url) ? .allow : .cancel)
    }
    func webView(_ v: WKWebView, didFailProvisionalNavigation n: WKNavigation!, withError e: Error) { problem("无法连接本机界面。请重新启动声笺。") }
    func webViewWebContentProcessDidTerminate(_ v: WKWebView) { problem("本机界面意外退出。请重新打开声笺。") }
    func webView(_ v: WKWebView, didFinish n: WKNavigation!) {
        label.isHidden = true
        browser.isHidden = false
        if smoke { check(0) }
    }
    func check(_ n: Int) {
        browser.evaluateJavaScript("""
            (()=>{ const q = s => document.querySelector(s);
              if(!window.exportStatus || !q('#draft') || location.hash || !window.webkit.messageHandlers.saveAudio) return '';
              if(getComputedStyle(q('main')).display!=='flex') return '';
              if(!q('#workspace').hidden && q('#voice').options.length && q('#swap')) return 'editor';
              if(!q('#onboarding').hidden && q('#space').textContent.length>4 && q('#welcomeTitle').textContent!=='未能连接声笺') return 'welcome';
              return ''; })()
            """) { [self] output, _ in
            if let s = output as? String, !s.isEmpty {
                print("OK native window \(s)")
                stop()
                NSApp.terminate(nil)
            } else if n > 240 { problem("本机界面没有就绪。") }
            else { DispatchQueue.main.asyncAfter(deadline: .now()+0.2) { self.check(n+1) } }
        }
    }
    func webView(_ v: WKWebView, runOpenPanelWith settings: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo, completionHandler finish: @escaping ([URL]?) -> Void) {
        guard frame.isMainFrame, trusted(frame.request.url) else { return finish(nil) }
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = settings.allowsMultipleSelection
        panel.canChooseDirectories = false
        panel.allowedContentTypes = [.audio, .mpeg4Movie, .quickTimeMovie, .movie]
        panel.beginSheetModal(for: window) { response in finish(response == .OK ? panel.urls : nil) }
    }
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, trusted(message.frameInfo.request.url),
              let params = message.body as? [String:String], let id = params["id"],
              id.range(of: "^[a-f0-9]{24}$", options: .regularExpression) != nil,
              var parts = URLComponents(url: endpoint, resolvingAgainstBaseURL: false) else { return }
        parts.fragment = nil
        parts.path = "/audio/" + id
        guard let url = parts.url else { return }
        var request = URLRequest(url: url)
        request.setValue(token, forHTTPHeaderField: "X-Shengjian")
        let panel = NSSavePanel()
        panel.allowedContentTypes = [.wav]
        panel.nameFieldStringValue = (params["name"] ?? "声笺.wav").replacingOccurrences(of: "/", with: "-")
        panel.beginSheetModal(for: window) { [self] result in
            guard result == .OK, let dest = panel.url else { return }
            let session = URLSession(configuration: .ephemeral)
            session.dataTask(with: request) { data, response, _ in
                var ok = false
                if let data, data.starts(with: [82,73,70,70]), (response as? HTTPURLResponse)?.statusCode == 200 {
                    do { try data.write(to: dest, options: .atomic); ok = true } catch {}
                }
                let js = ok ? "window.exportStatus(true)" : "window.exportStatus(false)"
                DispatchQueue.main.async { self.browser.evaluateJavaScript(js) }
            }.resume()
            session.finishTasksAndInvalidate()
        }
    }
}
