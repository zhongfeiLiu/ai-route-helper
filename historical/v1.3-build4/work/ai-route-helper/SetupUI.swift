import SwiftUI
import AppKit

/// App 自带的后端、检测脚本与 LuLu 安装包，启动时同步到 Surge LocalTools 目录。
enum HelperInstaller {
    static let tools = URL(fileURLWithPath: NSHomeDirectory() + "/Library/Application Support/Surge/LocalTools/AI-Node-Tools")
    static var helper: URL { tools.appendingPathComponent("helper") }

    static func sync() {
        guard let resources = Bundle.main.resourceURL?.appendingPathComponent("helper"),
              let files = try? FileManager.default.contentsOfDirectory(at: resources, includingPropertiesForKeys: nil) else { return }
        try? FileManager.default.createDirectory(at: helper, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        for file in files {
            // 检测脚本由 Surge 面板共用，放在上一级目录。
            let target = (file.lastPathComponent == "ai-node-panel.js" ? tools : helper).appendingPathComponent(file.lastPathComponent)
            guard let data = try? Data(contentsOf: file) else { continue }
            if let existing = try? Data(contentsOf: target), existing == data { continue }
            try? data.write(to: target, options: .atomic)
            try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: target.path)
        }
        try? FileManager.default.removeItem(at: helper.appendingPathComponent("__pycache__"))
    }
}

/// 助手启动时顺带拉起 LuLu（后台启动，不抢焦点）。
enum LuLuLauncher {
    static let bundleID = "com.objective-see.lulu.app"
    static let app = URL(fileURLWithPath: "/Applications/LuLu.app")
    static var installed: Bool { FileManager.default.fileExists(atPath: app.path) }
    static var running: Bool { !NSRunningApplication.runningApplications(withBundleIdentifier: bundleID).isEmpty }

    @MainActor static func ensureRunning() {
        guard installed, !running else { return }
        let config = NSWorkspace.OpenConfiguration()
        config.activates = false
        NSWorkspace.shared.openApplication(at: app, configuration: config) { _, _ in }
    }

    @MainActor static func openExtensionSettings() {
        let config = NSWorkspace.OpenConfiguration()
        NSWorkspace.shared.openApplication(at: app, configuration: config) { _, _ in }
        if let url = URL(string: "x-apple.systempreferences:com.apple.LoginItems-Settings.extension") {
            NSWorkspace.shared.open(url)
        }
    }
}

struct SetupStep: Identifiable {
    enum State { case done, todo, waiting }
    let id: String
    let title: String
    let detail: String
    let state: State
    let actionLabel: String?
    let admin: Bool
    let action: (@MainActor () -> Void)?
}

extension RouteModel {
    var setupSteps: [SetupStep] {
        guard let audit = guardAudit else { return [] }
        let lulu = audit.lulu
        let installed = lulu?.installed == true
        let active = lulu?.extension_active == true
        let rulesOK = lulu.map { $0.rules_readable && $0.rules_required > 0 && $0.rules_ok == $0.rules_required } ?? false
        let luluIDs: Set<String> = ["lulu_install", "lulu_open", "lulu_rules", "lulu_enable", "surge_open"]
        let others = audit.fixable.filter { !luluIDs.contains($0.fix ?? "") }
        return [
            SetupStep(id: "surge", title: "Surge 正在运行", detail: "Claude 只允许经 Surge 出网；Surge 不在时 Claude 无法联网，但不会泄露。",
                      state: audit.surge.running == true ? .done : .todo, actionLabel: "打开 Surge", admin: false,
                      action: { Task { await self.fix(["surge_open"]) } }),
            SetupStep(id: "install", title: "安装 LuLu 防火墙", detail: installed ? "已安装 v\(lulu?.version ?? "?")" : "使用助手内置的官方安装包（已校验签名）。",
                      state: installed ? .done : .todo, actionLabel: "安装", admin: true,
                      action: { Task { await self.fix(["lulu_install"]) } }),
            SetupStep(id: "extension", title: "允许 LuLu 网络扩展",
                      detail: active ? "已启用" : "在打开的「系统设置 → 登录项与扩展 → 网络扩展」里打开 LuLu；弹出“过滤网络内容”时选「允许」。这一步只能由你本人确认。",
                      state: active ? .done : installed ? .todo : .waiting, actionLabel: "去系统设置", admin: false,
                      action: { LuLuLauncher.openExtensionSettings() }),
            SetupStep(id: "rules", title: "写入 Claude 拦截规则",
                      detail: lulu.map { "\($0.rules_ok)/\($0.rules_required) 个 Claude 组件已限制为只能经本机代理出网" } ?? "等待 LuLu 就绪",
                      state: rulesOK ? .done : active ? .todo : .waiting, actionLabel: "写入规则", admin: true,
                      action: { Task { await self.fix(["lulu_rules"]) } }),
            SetupStep(id: "others", title: "处理其他泄露风险",
                      detail: others.isEmpty ? "IPv6、WebRTC、系统代理等均已处理" : others.map { $0.title }.joined(separator: "、"),
                      state: others.isEmpty ? .done : .todo, actionLabel: "一键修复", admin: others.contains { $0.admin == true },
                      action: { Task { await self.fix(others.compactMap { $0.fix }) } }),
        ]
    }
    var setupComplete: Bool { !setupSteps.isEmpty && setupSteps.allSatisfy { $0.state == .done } }
    /// LuLu 相关步骤未完成时需要向导（其他风险可以在守卫卡片里处理）。
    var setupNeeded: Bool { setupSteps.prefix(4).contains { $0.state != .done } }
}

struct SetupView: View {
    @Bindable var model: RouteModel
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            HStack(spacing: 14) {
                Image(nsImage: NSApp.applicationIconImage).resizable().frame(width: 52, height: 52)
                VStack(alignment: .leading, spacing: 4) {
                    Text("设置 Claude 防护").font(.title2.bold())
                    Text("按顺序完成以下步骤，之后助手会自动守护。").foregroundStyle(.secondary)
                }
                Spacer()
                if model.auditing || model.fixing { ProgressView().controlSize(.small) }
            }
            VStack(spacing: 0) {
                ForEach(Array(model.setupSteps.enumerated()), id: \.element.id) { index, step in
                    StepRow(index: index + 1, step: step, busy: model.fixing)
                    if index < model.setupSteps.count - 1 { Divider().padding(.leading, 44) }
                }
            }
            .padding(.vertical, 4)
            .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(.primary.opacity(0.06)))
            if let report = model.fixReport { Text(report).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true) }
            HStack {
                Button("重新检查") { Task { await model.auditGuard() } }.disabled(model.auditing || model.fixing)
                Spacer()
                if model.setupComplete {
                    Label("防护已就绪", systemImage: "checkmark.shield.fill").foregroundStyle(.green)
                    Button("完成") { model.finishSetup(); dismiss() }.buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction)
                } else {
                    Button("稍后") { model.finishSetup(); dismiss() }.keyboardShortcut(.cancelAction)
                }
            }
        }
        .padding(26).frame(width: 560)
        .task { await model.auditGuard() }
    }
}

private struct StepRow: View {
    let index: Int
    let step: SetupStep
    let busy: Bool
    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            ZStack {
                Circle().fill(step.state == .done ? Color.green : step.state == .todo ? Color.accentColor : Color.secondary.opacity(0.3)).frame(width: 24, height: 24)
                if step.state == .done { Image(systemName: "checkmark").font(.caption.bold()).foregroundStyle(.white) }
                else { Text("\(index)").font(.caption.bold()).foregroundStyle(.white) }
            }
            VStack(alignment: .leading, spacing: 3) {
                Text(step.title).font(.callout.weight(.semibold)).foregroundStyle(step.state == .waiting ? .secondary : .primary)
                Text(step.detail).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 10)
            if step.state == .todo, let label = step.actionLabel, let action = step.action {
                Button { action() } label: {
                    HStack(spacing: 4) {
                        if step.admin { Image(systemName: "lock.fill").font(.caption2) }
                        Text(label)
                    }
                }
                .buttonStyle(.borderedProminent).controlSize(.small).disabled(busy)
                .help(step.admin ? "需要输入一次管理员密码" : "")
            }
        }
        .padding(.horizontal, 14).padding(.vertical, 12)
    }
}
