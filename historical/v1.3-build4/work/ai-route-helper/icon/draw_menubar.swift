import AppKit
// 菜单栏模板图标：单色（黑+透明），系统自动适配深浅菜单栏。18pt 画布，按 scale 输出。
func draw(scale: CGFloat, alert: Bool, to path: String) {
    let px = Int(18 * scale)
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: px, pixelsHigh: px, bitsPerSample: 8, samplesPerPixel: 4,
                               hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    let ctx = NSGraphicsContext.current!.cgContext
    ctx.scaleBy(x: scale, y: scale)
    ctx.setStrokeColor(.black); ctx.setFillColor(.black)
    ctx.setLineCap(.round); ctx.setLineJoin(.round)
    // 盾牌（与 App 图标同形，缩到 18pt）
    let s = CGMutablePath()
    s.move(to: CGPoint(x: 9, y: 16.6))
    s.addCurve(to: CGPoint(x: 15.2, y: 14.4), control1: CGPoint(x: 11.2, y: 15.6), control2: CGPoint(x: 13.4, y: 14.9))
    s.addLine(to: CGPoint(x: 15.2, y: 9.2))
    s.addCurve(to: CGPoint(x: 9, y: 1.4), control1: CGPoint(x: 15.2, y: 5.4), control2: CGPoint(x: 12.2, y: 2.6))
    s.addCurve(to: CGPoint(x: 2.8, y: 9.2), control1: CGPoint(x: 5.8, y: 2.6), control2: CGPoint(x: 2.8, y: 5.4))
    s.addLine(to: CGPoint(x: 2.8, y: 14.4))
    s.addCurve(to: CGPoint(x: 9, y: 16.6), control1: CGPoint(x: 4.6, y: 14.9), control2: CGPoint(x: 6.8, y: 15.6))
    s.closeSubpath()
    ctx.addPath(s); ctx.setLineWidth(1.5); ctx.strokePath()
    if alert {
        // 风险状态：盾内改为感叹号
        ctx.setLineWidth(1.9)
        ctx.move(to: CGPoint(x: 9, y: 12.2)); ctx.addLine(to: CGPoint(x: 9, y: 7.6)); ctx.strokePath()
        ctx.fillEllipse(in: CGRect(x: 7.95, y: 4.3, width: 2.1, height: 2.1))
    } else {
        // 三条线路汇入出口节点
        ctx.setLineWidth(1.3)
        let hub = CGPoint(x: 9, y: 7.2)
        for (x, top) in [(5.6, 12.4), (9.0, 13.2), (12.4, 12.4)] as [(CGFloat, CGFloat)] {
            let p = CGMutablePath()
            p.move(to: CGPoint(x: x, y: top))
            if x == 9 { p.addLine(to: hub) } else {
                p.addLine(to: CGPoint(x: x, y: 10.2))
                p.addQuadCurve(to: hub, control: CGPoint(x: x, y: hub.y + 0.4))
            }
            ctx.addPath(p); ctx.strokePath()
            ctx.fillEllipse(in: CGRect(x: x - 1.05, y: top - 1.05, width: 2.1, height: 2.1))
        }
        ctx.fillEllipse(in: CGRect(x: hub.x - 1.7, y: hub.y - 1.7, width: 3.4, height: 3.4))
        ctx.move(to: CGPoint(x: 9, y: 5.5)); ctx.addLine(to: CGPoint(x: 9, y: 3.6)); ctx.strokePath()
    }
    NSGraphicsContext.restoreGraphicsState()
    try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: path))
}
for alert in [false, true] {
    let name = alert ? "MenuBarAlert" : "MenuBarIcon"
    draw(scale: 1, alert: alert, to: name + ".png")
    draw(scale: 2, alert: alert, to: name + "@2x.png")
    draw(scale: 8, alert: alert, to: name + "-preview.png")
}
print("ok")
