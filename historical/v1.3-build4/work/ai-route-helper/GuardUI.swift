import SwiftUI
import Foundation

struct GuardAudit: Decodable, Sendable {
    struct Legacy: Decodable, Sendable {
        let installed: Bool
        let launchd_loaded: Bool?
        let interval_seconds: Int?
        let frozen_marker_exists: Bool
    }
    struct Proxy: Decodable, Sendable { let matches_expected: Bool? }
    struct Surge: Decodable, Sendable { let running: Bool?; let enhanced_mode_enabled: Bool?; let outbound_mode: String? }
    struct IPv6: Decodable, Sendable { let global_unicast_present: Bool?; let global_unicast_count: Int? }
    struct Finding: Decodable, Identifiable, Sendable {
        let id: String; let title: String; let detail: String; let severity: String
        let fix: String?; let admin: Bool?; let fix_label: String?
    }
    struct Limit: Decodable, Identifiable, Sendable { let id: String; let title: String; let detail: String }
    struct LuLu: Decodable, Sendable {
        let installed: Bool; let version: String?; let extension_active: Bool?; let extension_running: Bool?
        let app_running: Bool?; let disabled: Bool?; let rules_required: Int; let rules_ok: Int; let rules_readable: Bool
    }
    let audited_at: Double
    let level: String?
    let title: String?
    let summary: String
    let legacy: Legacy
    let proxy: Proxy
    let surge: Surge
    let ipv6: IPv6
    let findings: [Finding]
    let limits: [Limit]?
    let errors: [String]
    let fixable_count: Int?
    let needs_admin: Bool?
    let lulu: LuLu?
    let routes: [String: String?]?
    let stun_blocked: Bool?
    let undo_available: Bool?

    var fixable: [Finding] { findings.filter { $0.fix != nil && $0.severity != "info" } }
    var color: Color { level == "protected" ? .green : level == "partial" ? .orange : .red }
    var symbol: String { level == "protected" ? "checkmark.shield.fill" : level == "partial" ? "exclamationmark.shield.fill" : "xmark.shield.fill" }
}
struct GuardEnvelope: Decodable { let ok: Bool; let guardInfo: GuardAudit
    enum CodingKeys: String, CodingKey { case ok; case guardInfo = "guard" }
}
struct FixEnvelope: Decodable {
    struct Item: Decodable { let id: String; let ok: Bool; let message: String }
    let ok: Bool; let message: String?; let results: [Item]?; let guardInfo: GuardAudit?
    enum CodingKeys: String, CodingKey { case ok, message, results; case guardInfo = "guard" }
}

/// 整张卡片可点：悬停高亮、手形光标、键盘/VoiceOver 可作为按钮触发。
struct InteractiveCard: ViewModifier {
    let tint: Color
    let label: String
    let action: () -> Void
    @State private var hovering = false
    @State private var cursorPushed = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.colorSchemeContrast) private var contrast
    func body(content: Content) -> some View {
        content
            .environment(\.cardHovering, hovering)
            .padding(16).frame(maxWidth: .infinity, alignment: .leading)
            .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 12))
            .background(tint.opacity(hovering ? 0.07 : 0), in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12)
                .strokeBorder(tint.opacity(contrast == .increased ? 0.9 : hovering ? 0.5 : 0.22), lineWidth: hovering ? 1.5 : 1))
            .contentShape(RoundedRectangle(cornerRadius: 12))
            .onTapGesture(perform: action)
            .onHover { inside in
                hovering = inside
                if inside && !cursorPushed { NSCursor.pointingHand.push(); cursorPushed = true }
                else if !inside && cursorPushed { NSCursor.pop(); cursorPushed = false }
            }
            .onDisappear { if cursorPushed { NSCursor.pop(); cursorPushed = false } }
            .animation(reduceMotion ? nil : .easeOut(duration: 0.12), value: hovering)
            .accessibilityElement(children: .contain)
            .accessibilityAddTraits(.isButton)
            .accessibilityAction(.default, action)  // AXPress / VoiceOver 回车 = 点击整卡
            .accessibilityHint(Text(label))
    }
}
private struct CardHoveringKey: EnvironmentKey { static let defaultValue = false }
extension EnvironmentValues {
    var cardHovering: Bool {
        get { self[CardHoveringKey.self] }
        set { self[CardHoveringKey.self] = newValue }
    }
}
extension View {
    func interactiveCard(tint: Color, label: String, action: @escaping () -> Void) -> some View {
        modifier(InteractiveCard(tint: tint, label: label, action: action))
    }
}

/// 卡片标题行：左侧分区名，右侧「详情 ›」提示，悬停时变为强调色。
struct CardHeader: View {
    let title: String
    let symbol: String
    var hint = "详情"
    @Environment(\.cardHovering) private var hovering
    var body: some View {
        HStack {
            Label(title, systemImage: symbol).font(.caption.weight(.semibold)).foregroundStyle(.secondary)
            Spacer()
            HStack(spacing: 2) {
                Text(hint)
                Image(systemName: "chevron.right").font(.caption2.weight(.semibold))
                    .offset(x: hovering ? 2 : 0)
            }
            .font(.caption.weight(.medium))
            .foregroundStyle(hovering ? Color.accentColor : .secondary)
            .accessibilityHidden(true)
        }
    }
}

/// 小图标按钮：悬停圆底反馈，必带无障碍标签。
struct IconButton: View {
    let symbol: String
    let label: String
    let action: () -> Void
    @State private var hovering = false
    @Environment(\.isEnabled) private var enabled
    var body: some View {
        Button(action: action) {
            Image(systemName: symbol)
                .frame(width: 24, height: 24)
                .background(Circle().fill(.primary.opacity(hovering && enabled ? 0.09 : 0)))
                .contentShape(Circle())
        }
        .buttonStyle(.plain)
        .foregroundStyle(!enabled ? AnyShapeStyle(.tertiary) : hovering ? AnyShapeStyle(.primary) : AnyShapeStyle(.secondary))
        .onHover { hovering = $0 }
        .help(label)
        .accessibilityLabel(label)
    }
}

struct GuardCard: View {
    @Bindable var model: RouteModel
    private var tint: Color { model.guardAudit?.color ?? .secondary }
    var body: some View {
        VStack(alignment: .leading, spacing: 9) {
            CardHeader(title: "Claude IP 守卫", symbol: "shield.lefthalf.filled")
            if let audit = model.guardAudit {
                Label(audit.title ?? audit.summary, systemImage: audit.symbol).font(.headline).foregroundStyle(audit.color)
                HStack(spacing: 6) {
                    Text(cardLine(audit)).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                    Spacer(minLength: 0)
                    if !audit.fixable.isEmpty {
                        Button(model.fixing ? "修复中…" : "一键修复") { model.confirmFix = true }
                            .controlSize(.small).buttonStyle(.borderedProminent).tint(audit.color).disabled(model.fixing)
                    }
                }
            } else {
                Label(model.guardError ?? "正在检查本机…", systemImage: "shield").font(.headline).foregroundStyle(.secondary)
                Text("只读本机状态，不联网").font(.caption).foregroundStyle(.secondary)
            }
        }
        .interactiveCard(tint: tint, label: "打开 Claude 守卫详情") { model.showGuard = true }
        .contextMenu {
            Button("查看守卫详情") { model.showGuard = true }
            Button("一键修复") { model.confirmFix = true }.disabled(model.guardAudit?.fixable.isEmpty != false || model.fixing)
            Button("重新检查") { Task { await model.auditGuard() } }.disabled(model.auditing)
            Divider()
            Button("设置向导…") { model.showSetup = true }
        }
        .accessibilityLabel("Claude IP 守卫，" + (model.guardAudit?.title ?? "检查中"))
    }
    private func cardLine(_ audit: GuardAudit) -> String {
        var parts: [String] = []
        if let lulu = audit.lulu { parts.append(lulu.installed ? "LuLu 规则 \(lulu.rules_ok)/\(lulu.rules_required)" : "LuLu 未安装") }
        parts.append(audit.fixable.isEmpty ? "无待修复项" : "\(audit.fixable.count) 项可修复")
        return parts.joined(separator: " · ")
    }
}

struct GuardDetailView: View {
    @Bindable var model: RouteModel
    @Environment(\.dismiss) private var dismiss
    @State private var showLimits = false
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            header
            if let audit = model.guardAudit {
                statusGrid(audit)
                Divider()
                if audit.findings.isEmpty {
                    Label("没有发现需要处理的问题", systemImage: "checkmark.circle").foregroundStyle(.green)
                } else {
                    ScrollView {
                        VStack(alignment: .leading, spacing: 12) {
                            ForEach(audit.findings) { FindingRow(finding: $0) }
                        }.frame(maxWidth: .infinity, alignment: .leading)
                    }.frame(maxHeight: 210)
                }
                if let limits = audit.limits, !limits.isEmpty {
                    DisclosureGroup("防护边界（无需处理）", isExpanded: $showLimits) {
                        VStack(alignment: .leading, spacing: 8) {
                            ForEach(limits) { item in
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(item.title).font(.callout)
                                    Text(item.detail).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                                }
                            }
                        }.padding(.top, 6).frame(maxWidth: .infinity, alignment: .leading)
                    }.font(.callout)
                }
                if let result = model.fixReport { Text(result).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true) }
                Text("本地检查：\(stamp(audit.audited_at))").font(.caption2).foregroundStyle(.secondary)
            } else {
                Text(model.guardError ?? "正在读取本地状态…").foregroundStyle(.secondary)
            }
            footer
        }.padding(26).frame(width: 600)
    }
    private var header: some View {
        HStack(spacing: 12) {
            Image(systemName: model.guardAudit?.symbol ?? "shield").font(.system(size: 30)).foregroundStyle(model.guardAudit?.color ?? .secondary)
            VStack(alignment: .leading, spacing: 4) {
                Text("Claude IP 泄露守卫").font(.title2.bold())
                Text(model.guardAudit?.title ?? "检查中…").foregroundStyle(model.guardAudit?.color ?? .secondary)
            }
            Spacer()
            Button(model.auditing ? "检查中…" : "重新检查") { Task { await model.auditGuard() } }.disabled(model.auditing || model.fixing)
        }
    }
    private func statusGrid(_ audit: GuardAudit) -> some View {
        Grid(alignment: .leading, horizontalSpacing: 22, verticalSpacing: 10) {
            row("LuLu 防火墙", luluText(audit), ok: luluOK(audit), symbol: "flame")
            row("Claude 分流", routeText(audit), ok: routeOK(audit), symbol: "arrow.triangle.branch")
            row("系统代理", audit.proxy.matches_expected == true ? "指向 Surge 127.0.0.1:6152" : "未指向 Surge", ok: audit.proxy.matches_expected == true, symbol: "network")
            row("增强模式", audit.surge.enhanced_mode_enabled == true ? "已开启" : "未开启", ok: audit.surge.enhanced_mode_enabled == true, symbol: "point.3.connected.trianglepath.dotted")
            row("IPv6", audit.ipv6.global_unicast_present == true ? "有公网地址 \(audit.ipv6.global_unicast_count ?? 0) 个" : "无公网地址", ok: audit.ipv6.global_unicast_present != true, symbol: "globe")
            row("WebRTC", audit.stun_blocked == true ? "STUN 已拦截" : "未拦截", ok: audit.stun_blocked == true, symbol: "video")
            row("旧出口哨兵", audit.legacy.launchd_loaded == true ? "运行中（有缺陷）" : "已停用", ok: audit.legacy.launchd_loaded != true, symbol: "clock.arrow.circlepath")
        }
    }
    private func luluOK(_ a: GuardAudit) -> Bool {
        guard let l = a.lulu else { return false }
        return l.installed && l.extension_active == true && l.disabled == false && l.rules_ok == l.rules_required && l.rules_required > 0
    }
    private func luluText(_ a: GuardAudit) -> String {
        guard let l = a.lulu else { return "未知" }
        if !l.installed { return "未安装" }
        if l.extension_active != true { return "扩展未启用" }
        if l.disabled == true { return "已关闭" }
        return "v\(l.version ?? "?") · Claude 拦截规则 \(l.rules_ok)/\(l.rules_required)"
    }
    private func routeOK(_ a: GuardAudit) -> Bool {
        guard let routes = a.routes, !routes.isEmpty else { return false }
        return routes.values.allSatisfy { ($0 ?? "DIRECT").uppercased() != "DIRECT" }
    }
    private func routeText(_ a: GuardAudit) -> String {
        guard let routes = a.routes, let first = routes["claude.ai"] ?? nil else { return "未知" }
        return routeOK(a) ? "经 " + first.replacingOccurrences(of: "::", with: " · ") : "存在直连"
    }
    private func row(_ title: String, _ value: String, ok: Bool, symbol: String) -> some View {
        GridRow {
            Label(title, systemImage: symbol).foregroundStyle(.secondary)
            HStack(spacing: 6) {
                Image(systemName: ok ? "checkmark.circle.fill" : "exclamationmark.circle.fill").foregroundStyle(ok ? .green : .orange)
                Text(value).font(.callout).lineLimit(1)
            }
        }
    }
    private var footer: some View {
        HStack {
            if model.guardAudit?.undo_available == true {
                Button("撤销上次修复") { Task { await model.undoFix() } }.disabled(model.fixing)
            }
            Spacer()
            Button("完成") { dismiss() }.keyboardShortcut(.cancelAction)
            if let audit = model.guardAudit, !audit.fixable.isEmpty {
                Button(model.fixing ? "修复中…" : "一键修复 \(audit.fixable.count) 项") { model.confirmFix = true }
                    .buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction).disabled(model.fixing)
            }
        }
    }
}

struct FindingRow: View {
    let finding: GuardAudit.Finding
    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: finding.severity == "critical" ? "exclamationmark.octagon.fill" : finding.severity == "warning" ? "exclamationmark.triangle.fill" : "info.circle")
                .foregroundStyle(finding.severity == "critical" ? .red : finding.severity == "warning" ? .orange : .secondary)
            VStack(alignment: .leading, spacing: 3) {
                Text(finding.title).font(.callout.weight(.semibold))
                Text(finding.detail).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 8)
            if finding.fix != nil {
                Text(finding.admin == true ? "可修复 · 需管理员" : "可修复").font(.caption2.weight(.medium))
                    .padding(.horizontal, 7).padding(.vertical, 3).background(.blue.opacity(0.1), in: Capsule()).foregroundStyle(.blue)
            } else {
                Text("需手动").font(.caption2).foregroundStyle(.secondary)
            }
        }
    }
}

struct FixConfirmText: View {
    let audit: GuardAudit
    var body: some View {
        Text(audit.fixable.map { "• " + ($0.fix_label ?? $0.title) }.joined(separator: "\n")
             + (audit.fixable.contains { $0.admin == true } ? "\n\n系统会弹出一次管理员授权。" : "")
             + "\n不会切换当前线路，也不会连接 Claude。修复记录可撤销。")
    }
}

// Every subprocess has an independent watchdog, including when its actor is blocked.
final class ProcessWatchdog: @unchecked Sendable {
    let process: Process
    private let lock = NSLock()
    private var expired = false
    init(_ process: Process) { self.process = process }
    var timedOut: Bool { lock.lock(); defer { lock.unlock() }; return expired }
    func stop() {
        lock.lock(); defer { lock.unlock() }
        guard process.isRunning else { return }
        expired = true
        process.terminate()
        DispatchQueue.global().asyncAfter(deadline: .now() + 2) { [self] in
            if process.isRunning { kill(process.processIdentifier, SIGKILL) }
        }
    }
}
