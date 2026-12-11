import Foundation
import Darwin

enum PackageSmokeCheck {
    static func runIfRequested() {
        guard CommandLine.arguments.contains("--verify-package") else { return }
        guard let resources = Bundle.main.resourceURL else { exit(1) }
        let process = Process()
        process.executableURL = resources.appendingPathComponent("runtime/python/bin/python3")
        process.arguments = ["-I", "-B", "-c", "import sys,ssl,json,plistlib; from pathlib import Path; p=Path(sys.argv[1]); sys.path.insert(0,str(p)); import backend,guard_status,guard_plus,speed; assert (p/'ai-node-panel.js').is_file(); assert (p/'LuLu_4.5.5.dmg').is_file(); print(json.dumps({'ok': True, 'python': sys.version.split()[0], 'bundle': str(p)}))", resources.appendingPathComponent("helper").path]
        do {
            try process.run()
            process.waitUntilExit()
            exit(process.terminationStatus)
        } catch {
            fputs("Package runtime verification failed\n", stderr)
            exit(1)
        }
    }
}
