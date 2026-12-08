// Draws Booth's app icon (1024×1024 PNG): a studio condenser mic in front of a waveform on a
// night-studio squircle. Plain Core Graphics — no SF Symbols, whose
// licence doesn't allow them in app icons.  Usage: MakeIcon out.png
import AppKit

let S: CGFloat = 1024
let out = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "icon.png"
let cs = CGColorSpace(name: CGColorSpace.displayP3)!
let ctx = CGContext(data: nil, width: Int(S), height: Int(S), bitsPerComponent: 8, bytesPerRow: 0, space: cs,
                    bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
func rgb(_ h: UInt32, _ a: CGFloat = 1) -> CGColor {
    CGColor(colorSpace: cs, components: [CGFloat((h >> 16) & 255) / 255, CGFloat((h >> 8) & 255) / 255, CGFloat(h & 255) / 255, a])!
}
func grad(_ cols: [CGColor], _ locs: [CGFloat]) -> CGGradient { CGGradient(colorsSpace: cs, colors: cols as CFArray, locations: locs)! }

// macOS icon grid: 824-pt rounded square centred on the canvas, with a soft drop shadow
let tile = CGRect(x: 100, y: 100, width: 824, height: 824)
let tilePath = CGPath(roundedRect: tile, cornerWidth: 185, cornerHeight: 185, transform: nil)
ctx.saveGState()
ctx.setShadow(offset: CGSize(width: 0, height: -10), blur: 28, color: rgb(0x000000, 0.35))
ctx.addPath(tilePath); ctx.setFillColor(rgb(0x231436)); ctx.fillPath()
ctx.restoreGState()
ctx.saveGState()
ctx.addPath(tilePath); ctx.clip()
ctx.drawLinearGradient(grad([rgb(0x4A2466), rgb(0x2A1840), rgb(0x150D24)], [0, 0.55, 1]),
                       start: CGPoint(x: 512, y: 924), end: CGPoint(x: 512, y: 100), options: [])
// a warm glow behind the mic
ctx.drawRadialGradient(grad([rgb(0xFF7A8A, 0.42), rgb(0xFF7A8A, 0)], [0, 1]),
                       startCenter: CGPoint(x: 512, y: 560), startRadius: 0,
                       endCenter: CGPoint(x: 512, y: 560), endRadius: 430, options: [])

// waveform: bars like the take strips, tallest in the middle, fading toward the edges
let n = 23, barW: CGFloat = 18, gap: CGFloat = 13
let total = CGFloat(n) * barW + CGFloat(n - 1) * gap
let x0 = 512 - total / 2, mid: CGFloat = 560
let heights: [CGFloat] = [40, 70, 55, 110, 85, 150, 120, 200, 165, 250, 210, 290, 215, 255, 170, 205, 125, 160, 90, 115, 60, 75, 42]
for i in 0..<n {
    let h = heights[i]
    let x = x0 + CGFloat(i) * (barW + gap)
    let d = abs(CGFloat(i) - CGFloat(n - 1) / 2) / (CGFloat(n - 1) / 2)
    let r = CGRect(x: x, y: mid - h / 2, width: barW, height: h)
    ctx.saveGState()
    ctx.addPath(CGPath(roundedRect: r, cornerWidth: barW / 2, cornerHeight: barW / 2, transform: nil)); ctx.clip()
    ctx.setAlpha(0.95 - 0.55 * d)
    ctx.drawLinearGradient(grad([rgb(0xFFC38A), rgb(0xFF7A8A), rgb(0xE0559A)], [0, 0.5, 1]),
                           start: CGPoint(x: 0, y: r.maxY), end: CGPoint(x: 0, y: r.minY), options: [])
    ctx.restoreGState()
}

// the mic: a dark halo so it reads in front of the bars
let cap = CGRect(x: 512 - 118, y: 430, width: 236, height: 380)
ctx.saveGState()
ctx.setShadow(offset: .zero, blur: 40, color: rgb(0x150D24, 0.9))
ctx.addPath(CGPath(roundedRect: cap.insetBy(dx: -18, dy: -18), cornerWidth: 136, cornerHeight: 136, transform: nil))
ctx.setFillColor(rgb(0x1C1030, 0.85)); ctx.fillPath()
ctx.restoreGState()
// capsule body, brushed metal
let capPath = CGPath(roundedRect: cap, cornerWidth: 118, cornerHeight: 118, transform: nil)
ctx.saveGState()
ctx.addPath(capPath); ctx.clip()
ctx.drawLinearGradient(grad([rgb(0xFBF8FF), rgb(0xD9D1E6), rgb(0xA79CBA), rgb(0xE6E0EF)], [0, 0.45, 0.8, 1]),
                       start: CGPoint(x: cap.minX, y: 0), end: CGPoint(x: cap.maxX, y: 0), options: [])
// grille: horizontal slots over the upper two thirds
ctx.setStrokeColor(rgb(0x5E5272, 0.55)); ctx.setLineWidth(7); ctx.setLineCap(.round)
var y = cap.maxY - 70
while y > cap.minY + 150 {
    ctx.move(to: CGPoint(x: cap.minX + 44, y: y)); ctx.addLine(to: CGPoint(x: cap.maxX - 44, y: y)); y -= 26
}
ctx.strokePath()
// a band where the grille meets the body
ctx.setFillColor(rgb(0x6D5F84, 0.55)); ctx.fill(CGRect(x: cap.minX, y: cap.minY + 120, width: cap.width, height: 14))
// specular highlight down the left
ctx.drawLinearGradient(grad([rgb(0xFFFFFF, 0), rgb(0xFFFFFF, 0.6), rgb(0xFFFFFF, 0)], [0, 0.4, 1]),
                       start: CGPoint(x: cap.minX + 14, y: 0), end: CGPoint(x: cap.minX + 120, y: 0), options: [])
ctx.restoreGState()
ctx.addPath(capPath); ctx.setStrokeColor(rgb(0x3B2E52, 0.6)); ctx.setLineWidth(4); ctx.strokePath()

// U-shaped holder, stem and base
ctx.setStrokeColor(rgb(0xD8D0E6)); ctx.setLineWidth(26); ctx.setLineCap(.round)
ctx.addArc(center: CGPoint(x: 512, y: 520), radius: 172, startAngle: .pi * 1.02, endAngle: .pi * 1.98, clockwise: false)
ctx.strokePath()
ctx.move(to: CGPoint(x: 512, y: 348)); ctx.addLine(to: CGPoint(x: 512, y: 262)); ctx.strokePath()
ctx.addPath(CGPath(roundedRect: CGRect(x: 512 - 120, y: 230, width: 240, height: 34), cornerWidth: 17, cornerHeight: 17, transform: nil))
ctx.setFillColor(rgb(0xD8D0E6)); ctx.fillPath()

// (no recording light here: Booth adds one to its Dock icon only while recording, at
// (800, 810) on this 1024 canvas -- see DockIcon in the app)

// a faint rim so the tile edge reads on dark docks
ctx.addPath(tilePath); ctx.setStrokeColor(rgb(0xFFFFFF, 0.10)); ctx.setLineWidth(4); ctx.strokePath()
ctx.restoreGState()

let rep = NSBitmapImageRep(cgImage: ctx.makeImage()!)
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: out))
print("wrote \(out)")
