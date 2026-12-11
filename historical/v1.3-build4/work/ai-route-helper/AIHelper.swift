import SwiftUI
import Observation
import AppKit

struct RouteNode: Decodable, Identifiable, Equatable, Sendable {
    let id: String
    let provider: String
    let name: String
    let short_name: String
    let ai: Double?
    let risk: Double?
    let ip: String
    let gpt: String
    let claude_api: String
    let claude_web: String
    let failures: [String]
    let measured_at: Double?
    let risk_queried_at: Double?
    let latency_ms: Double?
    let mbps: Double?
    let speed_at: Double?
    var label: String {
        var s = short_name
        for prefix in [provider + "·", provider + "::", provider + " · "] {
            if s.hasPrefix(prefix) { s.removeFirst(prefix.count) }
        }
        return s.replacingOccurrences(of: "[实验性] ", with: "").replacingOccurrences(of: "[实验性]", with: "")
    }
}
extension RouteNode {
    /// 风险档：低 <20、中 <60、未知、高。按档比较，避免 0 与 3 这种无意义差值压过巨大的速度差。
    var riskTier: Int {
        guard let risk else { return 2 }
        return risk < 20 ? 0 : risk < 60 ? 1 : 3
    }
    // 表头排序键：一律「数值越小越优」，首次点击即最优在前，再点反向。
    var gptSort: Double { -(ai ?? -1) }
    var riskSort: Double { risk ?? 101 }
    var latencySort: Double { latency_ms ?? .infinity }
    var speedSort: Double { -(mbps ?? -1) }
    /// 「最优路线」：GPT 可用 → 风险档低 → 速度快 → 延迟低 → 风险值低。
    static func best(_ a: RouteNode, _ b: RouteNode) -> Bool {
        if (a.ai ?? -1) != (b.ai ?? -1) { return (a.ai ?? -1) > (b.ai ?? -1) }
        if a.riskTier != b.riskTier { return a.riskTier < b.riskTier }
        if (a.mbps ?? -1) != (b.mbps ?? -1) { return (a.mbps ?? -1) > (b.mbps ?? -1) }
        if (a.latency_ms ?? .infinity) != (b.latency_ms ?? .infinity) { return (a.latency_ms ?? .infinity) < (b.latency_ms ?? .infinity) }
        if (a.risk ?? 101) != (b.risk ?? 101) { return (a.risk ?? 101) < (b.risk ?? 101) }
        return (a.provider + a.name) < (b.provider + b.name)
    }
    private static let aliases: [[String]] = [
        ["新加坡", "sg", "狮城", "singapore"], ["香港", "hk", "hong kong"], ["日本", "jp", "japan"],
        ["美国", "us", "usa", "america"], ["台湾", "tw", "taiwan"], ["韩国", "韩國", "kr", "korea"],
        ["英国", "uk", "gb", "britain"], ["德国", "de", "germany"], ["法国", "fr", "france"], ["泰国", "th", "thailand"],
    ]
    /// 空格分隔的每个词都要命中；地区名与缩写互认（节点名里「新加坡」被缩写成 SG）。
    func matches(_ query: String) -> Bool {
        let hay = (name + " " + short_name + " " + provider).lowercased()
        return query.lowercased().split(whereSeparator: \.isWhitespace).allSatisfy { word in
            let term = String(word)
            let group = Self.aliases.first { $0.contains(term) } ?? [term]
            return group.contains { hay.contains($0) }
        }
    }
}
struct CurrentRoute: Decodable, Equatable, Sendable {
    let group: String?
    let node: String?
    let policy_id: String?
    let label: String
    let mode: String
}
struct ScanState: Decodable, Equatable, Sendable {
    let running: Bool
    let stage: String
    let completed: Int
    let total: Int
    let started_at: Double?
    let finished_at: Double?
    let message: String
}
struct SpeedState: Decodable, Equatable, Sendable {
    let running: Bool
    let stage: String
    let completed: Int
    let total: Int
    let current: String?
    let message: String?
}
struct ProviderSummary: Decodable, Equatable, Sendable { let name: String; let count: Int }
struct Snapshot: Decodable, Equatable, Sendable {
    let ok: Bool
    let nodes: [RouteNode]
    let current: CurrentRoute
    let route_token: String
    let scan: ScanState
    let updated_at: Double?
    let partial: Bool
    let providers: [ProviderSummary]?
    let inventory_synced_at: Double?
    let protocol_version: Int
    let claude_locked: Bool
    let score_kind: String
    let speed: SpeedState?
}
struct Envelope: Decodable { let ok: Bool; let error: String?; let message: String? }
struct HelperError: LocalizedError { let message: String; var errorDescription: String? { message } }
actor Backend {
    // 优先用系统 Python（需已装 Xcode 或命令行工具，否则 /usr/bin/python3 只是安装提示桩）。
    let python: String = {
        let fm = FileManager.default
        let developerTools = fm.fileExists(atPath: "/Library/Developer/CommandLineTools/usr/bin/python3") || fm.fileExists(atPath: "/Applications/Xcode.app")
        if developerTools && fm.isExecutableFile(atPath: "/usr/bin/python3") { return "/usr/bin/python3" }
        return NSHomeDirectory() + "/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3"
    }()
    let script = NSHomeDirectory() + "/Library/Application Support/Surge/LocalTools/AI-Node-Tools/helper/backend.py"
    func call(_ args: [String]) throws -> Data {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: python)
        process.arguments = [script] + args
        let pipe = Pipe()
        process.standardOutput = pipe
        process.standardError = FileHandle.nullDevice
        guard FileManager.default.isExecutableFile(atPath: python), FileManager.default.fileExists(atPath: script) else {
            throw HelperError(message: "找不到本地助手组件，请重新安装或检查文件位置。")
        }
        try process.run()
        let watchdog = ProcessWatchdog(process)
        let deadline = DispatchWorkItem { watchdog.stop() }
        let limit: Double = args.first == "select" ? 180 : args.first?.hasPrefix("guard-") == true && args.first != "guard-status" ? 360 : 40
        DispatchQueue.global().asyncAfter(deadline: .now() + limit, execute: deadline)
        defer { deadline.cancel() }
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        if watchdog.timedOut { throw HelperError(message: "本地操作响应超时，状态尚未确认；请刷新后核对。") }
        guard let reply = try? JSONDecoder().decode(Envelope.self, from: data) else {
            throw HelperError(message: "本地助手返回了无法识别的数据，请刷新或检查组件版本。")
        }
        guard reply.ok else { throw HelperError(message: reply.error ?? "操作未完成，请刷新后再试。") }
        return data
    }
    func snapshot() throws -> Snapshot {
        let state = try JSONDecoder().decode(Snapshot.self, from: call(["snapshot"]))
        guard state.protocol_version == 2, state.claude_locked, state.score_kind == "gpt" else {
            throw HelperError(message: "检测组件的隐私契约不匹配，联网检测已锁定。请更新组件。")
        }
        return state
    }
    func guardSnapshot() throws -> GuardAudit { try JSONDecoder().decode(GuardEnvelope.self, from: call(["guard-status"])).guardInfo }
    func fix(_ args: [String]) throws -> FixEnvelope { try JSONDecoder().decode(FixEnvelope.self, from: call(args)) }
    func command(_ args: [String]) throws -> String? {
        let data = try call(args)
        return try JSONDecoder().decode(Envelope.self, from: data).message
    }
}
@Observable @MainActor final class RouteModel {
    var snapshot: Snapshot?
    var busy = false
    var refreshing = false
    var notice: String?
    var error: String?
    var provider = "全部"
    var help = false
    var selection: String?
    var detail: RouteNode?
    var pending: RouteNode?
    var search = ""
    var showGuard = false
    var guardAudit: GuardAudit?
    var guardError: String?
    var auditing = false
    var fixing = false
    var confirmFix = false
    var fixReport: String?
    var showSetup = false
    @ObservationIgnored private var setupOffered = false
    var connectionError: String?
    var lastStateAt: Double?
    var now = Date().timeIntervalSince1970 * 1000
    private var rankedNodes: [RouteNode] = []
    var ranks: [String: Int] = [:]
    private let guardBackend = Backend()
    @ObservationIgnored private var guardPollTask: Task<Void, Never>?
    private let backend = Backend()
    @ObservationIgnored private var pollTask: Task<Void, Never>?
    func startPolling() {
        guard pollTask == nil else { return }
        LuLuLauncher.ensureRunning()
        guardPollTask = Task { [weak self] in
            while !Task.isCancelled {
                guard let self else { return }
                await self.auditGuard()
                // 向导打开时用户正在系统设置里操作，缩短复查间隔。
                try? await Task.sleep(for: .seconds(self.showSetup ? 4 : 45))
            }
        }
        pollTask = Task { [weak self] in
            while !Task.isCancelled {
                guard let self else { return }
                await self.refresh()
                try? await Task.sleep(for: .seconds(self.scanning || self.speedRunning ? 3 : 12))
            }
        }
    }
    var scanning: Bool { snapshot?.scan.running == true }
    var speedRunning: Bool { snapshot?.speed?.running == true }
    var locked: Bool { busy || scanning }
    var nodes: [RouteNode] { rankedNodes }
    static let bestOrder = [KeyPathComparator(\RouteNode.id)]
    var sortOrder = RouteModel.bestOrder
    var customSort: Bool { sortOrder.first?.keyPath != \RouteNode.id }
    var visible: [RouteNode] {
        let filtered = nodes.filter { (provider == "全部" || $0.provider == provider) && (search.isEmpty || $0.matches(search)) }
        guard let comparator = sortOrder.first, customSort else { return filtered }  // nodes 已按最优排好
        let forward = comparator.order == .forward
        let path = comparator.keyPath
        func key(_ n: RouteNode) -> Double? {
            switch path {
            case \RouteNode.gptSort: return n.ai.map { -$0 }
            case \RouteNode.riskSort: return n.risk
            case \RouteNode.latencySort: return n.latency_ms
            case \RouteNode.speedSort: return n.mbps.map { -$0 }
            default: return nil
            }
        }
        let rank = ranks
        return filtered.sorted { a, b in
            switch (key(a), key(b)) {
            case (nil, nil): return (rank[a.id] ?? .max) < (rank[b.id] ?? .max)
            case (nil, _): return false          // 未测数据不论正反序都排最后
            case (_, nil): return true
            case let (x?, y?):
                if x != y { return forward ? x < y : x > y }
                return (rank[a.id] ?? .max) < (rank[b.id] ?? .max)
            }
        }
    }
    var stale: Bool { now - (lastStateAt ?? 0) > 30000 || connectionError != nil }
    var privacyReady: Bool { snapshot?.protocol_version == 2 && snapshot?.claude_locked == true && snapshot?.score_kind == "gpt" && !stale }
    var resultStale: Bool { now - (snapshot?.updated_at ?? 0) > 1800000 }
    var banner: String? {
        if let connectionError { return connectionError }
        if let mode = snapshot?.current.mode, mode != "rule" { return "当前不是规则模式；分组选择可能不是实际出口。" }
        if let error { return error }
        if snapshot?.partial == true { return "上次检测未完成，未完成项显示未知。" }
        return notice
    }
    var bannerPermanent: Bool { connectionError != nil || snapshot?.current.mode != "rule" || snapshot?.partial == true }
    func auditGuard() async {
        guard !auditing, !fixing else { return }
        auditing = true
        defer { auditing = false }
        do {
            guardAudit = try await guardBackend.guardSnapshot(); guardError = nil
            if !setupOffered {
                setupOffered = true
                if !UserDefaults.standard.bool(forKey: "setupDone") || setupNeeded { showSetup = true }
            }
        }
        catch { guardError = "本地审计未完成，保护状态未知" }
    }
    var currentNode: RouteNode? { nodes.first { $0.id == snapshot?.current.policy_id } }
    var routeLabel: String { currentNode.map { $0.provider + " · " + $0.label } ?? snapshot?.current.label ?? "正在读取…" }
    func refresh() async {
        guard !refreshing else { return }
        refreshing = true
        now = Date().timeIntervalSince1970 * 1000
        defer { refreshing = false }
        do {
            let next = try await backend.snapshot()
            if snapshot?.scan.running == true && !next.scan.running { notice = next.scan.message }
            if snapshot?.speed?.running == true && next.speed?.running == false, let message = next.speed?.message, !message.isEmpty { notice = message }
            snapshot = next; connectionError = nil
            rankedNodes = next.nodes.sorted(by: RouteNode.best)
            ranks = Dictionary(uniqueKeysWithValues: rankedNodes.enumerated().map { ($0.element.id, $0.offset + 1) })
            lastStateAt = now
            if provider != "全部" && !rankedNodes.contains(where: { $0.provider == provider }) { provider = "全部" }
        }
        catch { self.connectionError = error.localizedDescription }
    }
    func scan() async {
        guard !locked else { return }
        guard privacyReady else { error = "隐私限制尚未确认，已拒绝联网检测。"; return }
        busy = true; notice = nil
        defer { busy = false }
        do { notice = try await backend.command(["start-scan"]); await refresh() }
        catch { self.error = error.localizedDescription }
    }
    func speedTest(_ node: RouteNode) async {
        guard !busy, !scanning, !speedRunning else { return }
        busy = true; notice = nil
        defer { busy = false }
        do { notice = try await backend.command(["start-speed", "--ids", node.id]); await refresh() }
        catch { self.error = error.localizedDescription }
    }
    func finishSetup() {
        UserDefaults.standard.set(true, forKey: "setupDone")
        showSetup = false
    }
    func fixGuard() async { await fix([]) }
    func fix(_ items: [String]) async {
        guard !fixing else { return }
        fixing = true; fixReport = nil
        defer { fixing = false }
        do {
            let reply = try await guardBackend.fix(["guard-fix"] + (items.isEmpty ? [] : ["--items", items.joined(separator: ",")]))
            if let audit = reply.guardInfo { guardAudit = audit }
            let failed = (reply.results ?? []).filter { !$0.ok }
            fixReport = (reply.message ?? "修复完成。") + (failed.isEmpty ? "" : "\n未完成：" + failed.map { $0.message }.joined(separator: "；"))
            notice = reply.message
        } catch { fixReport = error.localizedDescription; notice = error.localizedDescription }
    }
    func undoFix() async {
        guard !fixing else { return }
        fixing = true
        defer { fixing = false }
        do {
            let reply = try await guardBackend.fix(["guard-undo"])
            if let audit = reply.guardInfo { guardAudit = audit }
            fixReport = reply.message
        } catch { fixReport = error.localizedDescription }
    }
    func cancel() async {
        guard !busy else { return }
        busy = true
        defer { busy = false }
        do { notice = try await backend.command(["cancel-scan"]) ?? "正在停止，保留上次结果。"; await refresh() }
        catch { self.error = error.localizedDescription }
    }
    func choose(_ node: RouteNode) {
        guard !locked else { return }
        if node.ai == nil || node.ai! < 100 { pending = node }
        else { Task { await use(node) } }
    }
    func use(_ node: RouteNode) async {
        guard !locked else { return }
        guard let token = snapshot?.route_token, !stale else { error = "当前线路状态尚未确认，请先刷新再选用。"; return }
        busy = true; notice = nil
        defer { busy = false }
        do {
            _ = try await backend.command(["select", "--id", node.id, "--expected", token])
            notice = "已选用 " + node.provider + " · " + node.label
            await refresh()
        } catch { let message = error.localizedDescription; await refresh(); self.error = message }
    }
}
func stamp(_ ms: Double?) -> String {
    guard let ms else { return "未检测" }
    let formatter = DateFormatter()
    formatter.locale = Locale(identifier: "zh_CN")
    formatter.timeZone = TimeZone(identifier: "Asia/Singapore")
    formatter.dateFormat = "MM-dd HH:mm"
    return formatter.string(from: Date(timeIntervalSince1970: ms / 1000))
}
func menuBarIcon(alert: Bool) -> NSImage {
    let image = NSImage(named: alert ? "MenuBarAlert" : "MenuBarIcon") ?? NSImage(systemSymbolName: "shield", accessibilityDescription: nil)!
    image.isTemplate = true
    image.size = NSSize(width: 18, height: 18)
    return image
}
func copyToPasteboard(_ text: String) {
    NSPasteboard.general.clearContents()
    NSPasteboard.general.setString(text, forType: .string)
}
func latencyText(_ ms: Double?) -> String { ms.map { String(Int($0)) + " ms" } ?? "—" }
func speedText(_ mbps: Double?) -> String { mbps.map { $0 >= 100 ? String(Int($0)) : $0.formatted(.number.precision(.fractionLength(1))) } ?? "—" }
func score(_ value: Double?) -> String { value.map { $0.formatted(.number.precision(.fractionLength(0...1))) } ?? "—" }
struct ScoreBadge: View {
    let value: Double?
    let risk: Bool
    private var color: Color {
        guard let value else { return .secondary }
        if risk { return value < 20 ? .green : value < 60 ? .orange : .red }
        return value >= 100 ? .green : value > 0 ? .orange : .red
    }
    var body: some View {
        Text(score(value)).font(.system(.body, design: .rounded, weight: .semibold)).monospacedDigit()
            .foregroundStyle(color).frame(width: 52, height: 26)
            .background(color.opacity(0.09), in: RoundedRectangle(cornerRadius: 6))
            .help(value == nil ? "尚未取得，未知不当作 0" : risk ? "越低越好 · 不是账号安全保证" : "越高越好 · 未登录端点检查")
            .accessibilityLabel((risk ? "IP 风险 " : "GPT 连通 ") + score(value))
    }
}
struct MainView: View {
    @Bindable var model: RouteModel
    @Environment(\.scenePhase) private var phase
    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                currentCard
                GuardCard(model: model).frame(width: 360)
            }.padding(20)
            Divider()
            controls
            if let scan = model.snapshot?.scan, scan.running {
                progress(scan.stage == "risk" ? "查询 IP 风险" : "检测 GPT 与出口 IP", scan.completed, scan.total)
            } else if let speed = model.snapshot?.speed, speed.running {
                progress(speed.stage == "bandwidth" ? "下载测速（约 10 秒/条）" : speed.stage == "waiting" ? "等待检测结束后测速" : "测量延迟", speed.completed, speed.total)
            }
            if let banner = model.banner { message(banner) }
            nodeTable
            Divider()
            HStack {
                Text("\(model.visible.count) / \(model.nodes.count) 条 · " + (model.customSort ? "自定义排序 · 点「排名」表头恢复最优" : "最优排序：GPT 可用 → 低风险 → 速度快 → 延迟低")).foregroundStyle(.secondary)
                Spacer()
                Label(model.privacyReady ? "Claude 联网检测已禁用" : "检测已锁定 · 组件待验证", systemImage: "lock.fill").foregroundStyle(.secondary)
            }.font(.caption).padding(.horizontal, 22).padding(.vertical, 11)
        }
        .frame(minWidth: 1000, minHeight: 560)
        .background(Color(nsColor: .windowBackgroundColor))
        .toolbar {
            ToolbarItem {
                Button { Task { await model.refresh() } } label: { Label("同步线路", systemImage: "arrow.triangle.2.circlepath") }
                    .disabled(model.refreshing).help("读取 Surge 已加载的订阅线路，不重新下载机场订阅，也不切换线路")
            }
            ToolbarItem {
                Button { model.showGuard = true } label: {
                    Label { Text("Claude 守卫") } icon: {
                        Image(systemName: model.guardAudit?.symbol ?? "shield").foregroundStyle(model.guardAudit?.color ?? .secondary)
                    }
                }.help(model.guardAudit?.title ?? "Claude 守卫")
            }
            ToolbarItem {
                Button { model.help = true } label: { Label("使用说明", systemImage: "questionmark.circle") }
            }
        }
        .task { model.startPolling() }
        .onChange(of: phase) { if phase == .active { Task { await model.refresh() } } }
        .sheet(item: $model.detail) { node in DetailView(node: node) }
        .sheet(isPresented: $model.help) { HelpView() }
        .sheet(isPresented: $model.showSetup) { SetupView(model: model) }
        .sheet(isPresented: $model.showGuard) {
            GuardDetailView(model: model)
                .alert("一键修复以下问题？", isPresented: $model.confirmFix) { fixButtons } message: { if let a = model.guardAudit { FixConfirmText(audit: a) } }
        }
        .alert("一键修复以下问题？", isPresented: Binding(get: { model.confirmFix && !model.showGuard }, set: { if !$0 { model.confirmFix = false } })) { fixButtons } message: { if let a = model.guardAudit { FixConfirmText(audit: a) } }
        .alert(model.pending?.ai == nil ? "该节点尚未完成检测" : "该节点未全部通过检测", isPresented: Binding(get: { model.pending != nil }, set: { if !$0 { model.pending = nil } })) {
            if let node = model.pending {
                Button("取消", role: .cancel) { model.pending = nil }
                Button("仍然使用") { model.pending = nil; Task { await model.use(node) } }
            }
        } message: { Text("仍要选用吗？这会同步更改机场子节点与 Surge 的总节点选择。本助手仍不发起 Claude 检测。") }
    }
    @ViewBuilder private var fixButtons: some View {
        Button("取消", role: .cancel) { model.confirmFix = false }
        Button("开始修复") { model.confirmFix = false; Task { await model.fixGuard() } }
    }
    private var currentCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            CardHeader(title: "当前总节点选择", symbol: "point.3.connected.trianglepath.dotted", hint: model.stale ? "待刷新" : "详情")
            Text(model.routeLabel).font(.headline).lineLimit(1).foregroundStyle(model.stale ? .secondary : .primary).help(model.snapshot?.current.label ?? "")
            HStack(spacing: 8) {
                Text("GPT").font(.caption).foregroundStyle(.secondary)
                ScoreBadge(value: model.currentNode?.ai, risk: false)
                Text("IP 风险").font(.caption).foregroundStyle(.secondary)
                ScoreBadge(value: model.currentNode?.risk, risk: true)
                Text("延迟").font(.caption).foregroundStyle(.secondary)
                Text(latencyText(model.currentNode?.latency_ms)).font(.callout.monospacedDigit())
                Text("速度").font(.caption).foregroundStyle(.secondary)
                Text(speedText(model.currentNode?.mbps)).font(.callout.monospacedDigit())
                Spacer()
                Text(model.currentNode == nil ? "未在已测节点中匹配" : "最近检测值").font(.caption2).foregroundStyle(.secondary)
            }
        }
        .interactiveCard(tint: model.stale ? .orange : .secondary, label: "查看当前线路详情") {
            if let node = model.currentNode { model.detail = node } else { Task { await model.refresh() } }
        }
        .contextMenu {
            Button("查看当前线路详情") { if let node = model.currentNode { model.detail = node } }.disabled(model.currentNode == nil)
            Button("测速当前线路") { if let node = model.currentNode { Task { await model.speedTest(node) } } }
                .disabled(model.currentNode == nil || model.busy || model.scanning || model.speedRunning)
            Button("同步线路") { Task { await model.refresh() } }
        }
    }
    private var controls: some View {
        HStack(spacing: 12) {
            Picker("订阅", selection: $model.provider) {
                Text("全部订阅 · \(model.nodes.count)").tag("全部")
                ForEach(model.snapshot?.providers ?? [], id: \.name) { provider in Text("\(provider.name) · \(provider.count)").tag(provider.name) }
            }.labelsHidden().frame(width: 170)
            TextField("搜索节点或地区，如 新加坡", text: $model.search).textFieldStyle(.roundedBorder).frame(maxWidth: 210)
            if model.customSort {
                Button { model.sortOrder = RouteModel.bestOrder } label: { Label("恢复最优排序", systemImage: "arrow.up.arrow.down") }
                    .controlSize(.small).help("按 GPT 可用 → 风险档 → 速度 → 延迟 排序")
            }
            Spacer(minLength: 8)
            VStack(alignment: .trailing, spacing: 3) {
                Text(model.scanning ? "检测中 · 显示上次结果" : "检测 \(stamp(model.snapshot?.updated_at))").font(.caption).foregroundStyle(.secondary)
                Text(model.resultStale && model.snapshot?.updated_at != nil ? "结果已过期，建议重测" : "自动跟随 Surge 订阅线路").font(.caption2).foregroundStyle(model.resultStale ? .orange : .secondary)
            }
            if model.scanning {
                Button("停止检测", role: .cancel) { Task { await model.cancel() } }.disabled(model.busy)
            } else {
                Button { Task { await model.scan() } } label: { Label(model.busy ? "处理中…" : "检测全部 \(model.nodes.count)", systemImage: "bolt.fill") }
                    .buttonStyle(.borderedProminent).controlSize(.large).disabled(model.busy || !model.privacyReady)
                    .help("检测 GPT 与 IP 风险，随后测全部节点延迟、排名前 8 的下载速度；不请求 Claude、不切换线路。")
            }
        }.padding(.horizontal, 22).padding(.vertical, 14)
    }
    private func progress(_ title: String, _ done: Int, _ total: Int) -> some View {
        HStack(spacing: 12) {
            Text(title).font(.caption).foregroundStyle(.secondary)
            ProgressView(value: Double(done), total: Double(max(total, 1)))
            Text("\(done) / \(total)").font(.caption.monospacedDigit()).foregroundStyle(.secondary)
        }.padding(.horizontal, 22).padding(.bottom, 12)
    }
    private func message(_ text: String) -> some View {
        HStack(spacing: 8) {
            Image(systemName: model.error != nil || model.bannerPermanent ? "exclamationmark.triangle" : "info.circle")
            Text(text).font(.caption)
            Spacer()
            if !model.bannerPermanent {
                Button { model.notice = nil; model.error = nil } label: { Image(systemName: "xmark") }.buttonStyle(.plain).help("收起消息")
            }
        }.foregroundStyle(.secondary).padding(.horizontal, 24).padding(.bottom, 10)
    }
    private var nodeTable: some View {
        Table(model.visible, selection: $model.selection, sortOrder: $model.sortOrder) {
            TableColumn("排名", value: \.id) { node in Text(String(model.ranks[node.id] ?? 0)).foregroundStyle(.secondary).monospacedDigit() }.width(36)
            TableColumn("节点 / 订阅") { node in
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 7) {
                        Text(node.label).fontWeight(node.id == model.snapshot?.current.policy_id ? .semibold : .regular).lineLimit(1)
                        if node.id == model.snapshot?.current.policy_id { Image(systemName: "checkmark.circle.fill").foregroundStyle(.blue).help("总节点选择正在使用") }
                    }
                    Text(node.provider).font(.caption2).foregroundStyle(.secondary)
                }.frame(height: 38).help(node.name)
            }.width(min: 240, ideal: 320)
            TableColumn("GPT 连通", value: \.gptSort) { node in ScoreBadge(value: node.ai, risk: false) }.width(90)
            TableColumn("IP 风险", value: \.riskSort) { node in ScoreBadge(value: node.risk, risk: true) }.width(80)
            TableColumn("延迟", value: \.latencySort) { node in LatencyCell(ms: node.latency_ms) }.width(70)
            TableColumn("速度 Mbps", value: \.speedSort) { node in SpeedCell(model: model, node: node) }.width(90)
            TableColumn("操作") { node in
                HStack(spacing: 12) {
                    Button(node.id == model.snapshot?.current.policy_id ? "使用中" : "使用") { model.choose(node) }
                        .buttonStyle(.bordered).tint(.blue).controlSize(.small).frame(width: 58)
                        .disabled(model.locked || model.stale || node.id == model.snapshot?.current.policy_id)
                        .help("同步选择机场子节点和总节点选择；不启用 Claude 网络请求")
                    IconButton(symbol: "info.circle", label: "查看 \(node.label) 的检测详情") { model.detail = node }
                }
            }.width(110)
        }.tableStyle(.inset(alternatesRowBackgrounds: true))
            .contextMenu(forSelectionType: String.self) { ids in
                if let id = ids.first, let node = model.nodes.first(where: { $0.id == id }) {
                    Button("使用此线路") { model.choose(node) }
                        .disabled(model.locked || model.stale || node.id == model.snapshot?.current.policy_id)
                    Button("测速") { Task { await model.speedTest(node) } }.disabled(model.busy || model.scanning || model.speedRunning)
                    Button("查看详情") { model.detail = node }
                    Divider()
                    Button("复制节点名") { copyToPasteboard(node.name) }
                    Button("复制出口 IP") { copyToPasteboard(node.ip) }.disabled(node.ip.isEmpty)
                }
            } primaryAction: { ids in
                // 双击或回车：查看详情（切换线路需明确点「使用」）
                if let id = ids.first, let node = model.nodes.first(where: { $0.id == id }) { model.detail = node }
            }
            .overlay {
                if model.snapshot != nil && model.visible.isEmpty { ContentUnavailableView("没有匹配线路", systemImage: "magnifyingglass", description: Text("尝试其他订阅或搜索词。")) }
            }
    }
}
struct LatencyCell: View {
    let ms: Double?
    private var color: Color {
        guard let ms else { return .secondary }
        return ms < 500 ? .green : ms < 1000 ? .orange : .red
    }
    var body: some View {
        Text(latencyText(ms)).monospacedDigit().font(.callout).foregroundStyle(color)
            .help("经该节点建立可用连接的耗时（Surge test-policy）")
    }
}
struct SpeedCell: View {
    let model: RouteModel
    let node: RouteNode
    private var color: Color {
        guard let v = node.mbps else { return .secondary }
        return v >= 20 ? .green : v >= 5 ? .orange : .red
    }
    var body: some View {
        HStack(spacing: 6) {
            if model.snapshot?.speed?.current == node.id {
                ProgressView().controlSize(.small)
            } else {
                Text(speedText(node.mbps)).monospacedDigit().font(.callout.weight(.medium)).foregroundStyle(color)
            }
            Spacer(minLength: 0)
            IconButton(symbol: "speedometer", label: "单独测速此节点（约 10 秒、10 MB 流量，不切换线路）") { Task { await model.speedTest(node) } }
                .disabled(model.busy || model.scanning || model.speedRunning)
        }
    }
}
struct DetailView: View {
    let node: RouteNode
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            Text(node.provider + " · " + node.label).font(.title2.bold())
            Text(node.name).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
            Grid(alignment: .leading, horizontalSpacing: 28, verticalSpacing: 12) {
                line("GPT 连通", score(node.ai) + " / 100")
                line("IP 风险", score(node.risk) + " / 100")
                line("GPT / Codex", node.gpt)
                line("Claude API", node.claude_api)
                line("Claude 网页", node.claude_web)
                line("出口 IP", node.ip.isEmpty ? "未取得" : node.ip)
                line("延迟", latencyText(node.latency_ms))
                line("下载速度", node.mbps.map { speedText($0) + " Mbps" } ?? "未测（列表中点测速图标单测）")
                line("测速时间", stamp(node.speed_at))
                line("GPT 检测", stamp(node.measured_at))
                line("风险查询", stamp(node.risk_queried_at))
            }
            if !node.failures.isEmpty { Text(node.failures.joined(separator: " · ")).font(.callout).foregroundStyle(.orange) }
            Divider()
            Text("端点可达不等于登录后一定可用；IP 风险不是账号安全评分。风险缓存最多 15 分钟，不同网站可能使用不同出口。")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            HStack { Spacer(); Button("完成") { dismiss() }.keyboardShortcut(.defaultAction) }
        }.padding(26).frame(width: 460)
    }
    private func line(_ title: String, _ value: String) -> some View {
        GridRow { Text(title).foregroundStyle(.secondary); Text(value).textSelection(.enabled) }
    }
}
struct HelpView: View {
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Label("AI 线路助手", systemImage: "network").font(.title2.bold())
            Text("1. 一键检测 → GPT、IP 风险、延迟、速度依次完成并自动排序\n2. 点击「使用」→ 同步选中机场子节点和总节点选择\n3. 守卫卡片发现问题时点「一键修复」，无需了解细节")
            Divider()
            Text("GPT 连通分越高优先；同分时风险越低优先。未知显示 —，不会当作 0。")
            Text("GPT 连通分：ChatGPT、Codex、OpenAI API 各检测两次，统计通过比例。Claude / Anthropic 请求已在本助手中禁用，不计入分数；100 分不保证账号登录或实际生成成功。")
            Text("延迟：经该节点建立可用连接的耗时。速度：Surge 内置下载测速中位数（Mbps），每条约 10 秒、10 MB；一键检测只测排名前 8，其余可单测。")
            Text("IP 风险：ProxyCheck 的 0–100 风险值，越低越好。它不是 OpenAI/Anthropic 的账号风控分。最多缓存 15 分钟，结果超过 30 分钟建议重测。")
            Text("检测期间不改任何线路选择。停止后保留上次完整结果；关闭本窗口不会停止已经启动的检测。不同机场的两级选用不是原子操作，失败时会尽可能安全回退。")
            Text("自动同步 Surge「总节点选择」内所有已加载订阅分组的节点；Surge 更新后新增或删除的节点会自动跟随。同步不是重新下载机场订阅；EEox 仍是已导入的转接快照。不设开机启动，不自动换到第一名。")
                .foregroundStyle(.secondary)
            HStack { Spacer(); Button("知道了") { dismiss() }.keyboardShortcut(.defaultAction) }
        }.font(.callout).padding(28).frame(width: 490)
    }
}
@main struct AIRouteApp: App {
    @State private var model = RouteModel()
    init() { HelperInstaller.sync() }
    var body: some Scene {
        Window("AI 线路助手", id: "main") { MainView(model: model) }
            .defaultSize(width: 940, height: 760)
            .commands {
                CommandMenu("线路") {
                    Button("一键检测") { Task { await model.scan() } }.keyboardShortcut("r").disabled(model.locked || !model.privacyReady)
                    Button("停止检测") { Task { await model.cancel() } }.keyboardShortcut(".").disabled(!model.scanning || model.busy)
                    Button("同步线路") { Task { await model.refresh() } }.keyboardShortcut("r", modifiers: [.command, .shift])
                    Button("设置向导…") { model.showSetup = true }
                    Button("Claude 守卫") { model.showGuard = true; Task { await model.auditGuard() } }.keyboardShortcut("g", modifiers: [.command, .shift])
                    Divider()
                    Button("使用所选节点") { if let node = model.nodes.first(where: { $0.id == model.selection }) { model.choose(node) } }
                        .keyboardShortcut(.return, modifiers: .command).disabled(model.selection == nil || model.locked)
                }
                CommandGroup(replacing: .help) { Button("评分与使用说明") { model.help = true }.keyboardShortcut("?", modifiers: .command) }
            }
        MenuBarExtra { MenuContent(model: model) } label: {
            // 模板图：系统按菜单栏深浅自动着色；守卫发现风险时换成感叹号盾牌。
            Image(nsImage: menuBarIcon(alert: model.guardAudit?.level == "risk"))
                .accessibilityLabel("AI 线路助手 · " + (model.guardAudit?.title ?? "检查中"))
        }
    }
}
struct MenuContent: View {
    let model: RouteModel
    @Environment(\.openWindow) private var openWindow
    var body: some View {
        Text(model.routeLabel)
        Text("守卫：" + (model.guardAudit?.title ?? "检查中"))
        Button("打开 AI 线路助手") { openWindow(id: "main"); NSApp.activate() }
        Button(model.scanning ? "正在检测…" : "一键检测") { Task { await model.scan() } }.disabled(model.locked || !model.privacyReady)
        Divider()
        Button("退出") { NSApp.terminate(nil) }.keyboardShortcut("q")
    }
}
