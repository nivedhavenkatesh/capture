import Foundation

/// Runs the Python doc generator (`uv run feedback-gen <session>`) after a recording stops.
enum Generator {
    static var generatorDir: String? {
        if let s = Bundle.main.object(forInfoDictionaryKey: "FCGeneratorDir") as? String, !s.isEmpty { return s }
        return nil
    }

    static func findUV() -> String? {
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        for p in ["\(home)/.local/bin/uv", "/opt/homebrew/bin/uv", "/usr/local/bin/uv", "\(home)/.cargo/bin/uv"]
        where FileManager.default.isExecutableFile(atPath: p) { return p }
        return nil
    }

    static func run(session: URL, completion: @escaping (_ ok: Bool, _ message: String) -> Void) {
        guard let dir = generatorDir else { return completion(false, "Generator path missing from app Info.plist") }
        guard let uv = findUV() else { return completion(false, "uv not found") }

        let log = session.appendingPathComponent("generate.log")
        FileManager.default.createFile(atPath: log.path, contents: nil)
        guard let handle = try? FileHandle(forWritingTo: log) else { return completion(false, "Cannot write log") }

        let p = Process()
        p.executableURL = URL(fileURLWithPath: uv)
        p.arguments = ["run", "--project", dir, "feedback-gen", session.path]
        p.currentDirectoryURL = URL(fileURLWithPath: dir)
        var env = ProcessInfo.processInfo.environment
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        env["PATH"] = "\(home)/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        p.environment = env
        p.standardOutput = handle
        p.standardError = handle
        p.terminationHandler = { proc in
            try? handle.close()
            DispatchQueue.main.async {
                completion(proc.terminationStatus == 0,
                           proc.terminationStatus == 0 ? "Done" : "Generator failed — see generate.log")
            }
        }
        do { try p.run() } catch { completion(false, error.localizedDescription) }
    }

    /// Uploads the session's doc and returns its share link (or takes it down with stop: true).
    static func share(session: URL, stop: Bool = false, completion: @escaping (_ ok: Bool, _ output: String, _ note: String) -> Void) {
        guard let dir = generatorDir else { return completion(false, "Generator path missing from app Info.plist", "") }
        guard let uv = findUV() else { return completion(false, "uv not found", "") }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: uv)
        p.arguments = ["run", "--project", dir, "feedback-share", session.path] + (stop ? ["--stop"] : [])
        p.currentDirectoryURL = URL(fileURLWithPath: dir)
        var env = ProcessInfo.processInfo.environment
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        env["PATH"] = "\(home)/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        p.environment = env
        let out = Pipe(), errPipe = Pipe()
        p.standardOutput = out
        p.standardError = errPipe
        p.terminationHandler = { proc in
            let o = String(data: out.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
            let e = String(data: errPipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
            let last = { (s: String) in s.split(separator: "\n").map(String.init).last(where: { !$0.isEmpty }) ?? "" }
            DispatchQueue.main.async {
                completion(proc.terminationStatus == 0, last(proc.terminationStatus == 0 ? o : e), last(e))
            }
        }
        do { try p.run() } catch { completion(false, error.localizedDescription, "") }
    }
}
