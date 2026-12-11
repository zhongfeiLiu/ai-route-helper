import AppKit

let size: CGFloat = 1024
let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 1024, pixelsHigh: 1024, bitsPerSample: 8, samplesPerPixel: 4,
                           hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
NSGraphicsContext.saveGraphicsState()
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
let ctx = NSGraphicsContext.current!.cgContext
let cs = CGColorSpaceCreateDeviceRGB()
func c(_ r: CGFloat, _ g: CGFloat, _ b: CGFloat, _ a: CGFloat = 1) -> CGColor { CGColor(red: r/255, green: g/255, blue: b/255, alpha: a) }

// macOS 图标网格：824 内容区，四周 100 留白
let body = CGRect(x: 100, y: 100, width: 824, height: 824)
let squircle = CGPath(roundedRect: body, cornerWidth: 185, cornerHeight: 185, transform: nil)
ctx.saveGState()
ctx.setShadow(offset: CGSize(width: 0, height: -12), blur: 28, color: c(0, 0, 0, 0.28))
ctx.addPath(squircle); ctx.setFillColor(c(30, 27, 75)); ctx.fillPath()
ctx.restoreGState()
ctx.saveGState(); ctx.addPath(squircle); ctx.clip()
let bg = CGGradient(colorsSpace: cs, colors: [c(49, 46, 129), c(67, 56, 202), c(14, 116, 144)] as CFArray, locations: [0, 0.55, 1])!
ctx.drawLinearGradient(bg, start: CGPoint(x: 150, y: 924), end: CGPoint(x: 874, y: 100), options: [])
// 顶部柔光
let glow = CGGradient(colorsSpace: cs, colors: [c(255, 255, 255, 0.18), c(255, 255, 255, 0)] as CFArray, locations: [0, 1])!
ctx.drawRadialGradient(glow, startCenter: CGPoint(x: 360, y: 860), startRadius: 0, endCenter: CGPoint(x: 360, y: 860), endRadius: 560, options: [])
ctx.restoreGState()

// 盾牌
let shield = CGMutablePath()
shield.move(to: CGPoint(x: 512, y: 810))
shield.addCurve(to: CGPoint(x: 762, y: 718), control1: CGPoint(x: 600, y: 770), control2: CGPoint(x: 690, y: 740))
shield.addLine(to: CGPoint(x: 762, y: 500))
shield.addCurve(to: CGPoint(x: 512, y: 214), control1: CGPoint(x: 762, y: 350), control2: CGPoint(x: 640, y: 262))
shield.addCurve(to: CGPoint(x: 262, y: 500), control1: CGPoint(x: 384, y: 262), control2: CGPoint(x: 262, y: 350))
shield.addLine(to: CGPoint(x: 262, y: 718))
shield.addCurve(to: CGPoint(x: 512, y: 810), control1: CGPoint(x: 334, y: 740), control2: CGPoint(x: 424, y: 770))
shield.closeSubpath()
ctx.saveGState()
ctx.setShadow(offset: CGSize(width: 0, height: -10), blur: 30, color: c(10, 10, 40, 0.45))
ctx.addPath(shield); ctx.setFillColor(c(255, 255, 255, 0.14)); ctx.fillPath()
ctx.restoreGState()
ctx.addPath(shield); ctx.setStrokeColor(c(255, 255, 255, 0.92)); ctx.setLineWidth(26); ctx.setLineJoin(.round); ctx.strokePath()

// 三条线路汇入一个出口节点
let hub = CGPoint(x: 512, y: 420)
ctx.setLineCap(.round)
let routes: [(CGPoint, CGPoint, CGColor)] = [
    (CGPoint(x: 352, y: 640), CGPoint(x: 352, y: 520), c(165, 180, 252)),
    (CGPoint(x: 512, y: 680), CGPoint(x: 512, y: 560), c(255, 255, 255)),
    (CGPoint(x: 672, y: 640), CGPoint(x: 672, y: 520), c(103, 232, 249)),
]
for (start, bend, color) in routes {
    let p = CGMutablePath()
    p.move(to: start)
    p.addLine(to: bend)
    p.addQuadCurve(to: hub, control: CGPoint(x: bend.x, y: hub.y + 20))
    ctx.addPath(p); ctx.setStrokeColor(color); ctx.setLineWidth(30); ctx.strokePath()
    ctx.setFillColor(color)
    ctx.fillEllipse(in: CGRect(x: start.x - 30, y: start.y - 30, width: 60, height: 60))
}
// 出口节点：亮青色 + 光晕
let halo = CGGradient(colorsSpace: cs, colors: [c(52, 211, 153, 0.55), c(52, 211, 153, 0)] as CFArray, locations: [0, 1])!
ctx.drawRadialGradient(halo, startCenter: hub, startRadius: 0, endCenter: hub, endRadius: 120, options: [])
ctx.setFillColor(c(52, 211, 153))
ctx.fillEllipse(in: CGRect(x: hub.x - 52, y: hub.y - 52, width: 104, height: 104))
ctx.setFillColor(c(255, 255, 255))
ctx.fillEllipse(in: CGRect(x: hub.x - 22, y: hub.y - 22, width: 44, height: 44))
// 出口向下的短线
ctx.setStrokeColor(c(52, 211, 153)); ctx.setLineWidth(30)
ctx.move(to: CGPoint(x: hub.x, y: hub.y - 52)); ctx.addLine(to: CGPoint(x: hub.x, y: 300)); ctx.strokePath()

// 测速弧（右下角小仪表）
let gauge = CGPoint(x: 512, y: 300)
ctx.setStrokeColor(c(255, 255, 255, 0.0))
NSGraphicsContext.restoreGraphicsState()
let out = URL(fileURLWithPath: CommandLine.arguments[1])
try! rep.representation(using: .png, properties: [:])!.write(to: out)
print("ok", out.path)
