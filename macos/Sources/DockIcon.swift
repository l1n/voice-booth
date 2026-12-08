import AppKit

/// The Dock icon gets a red recording light while Booth is recording (room tone included) and
/// goes back to the plain icon when it stops. The light sits where macos/icon/MakeIcon.swift
/// leaves room for it: centre (800, 810), radius 34, on the 1024-point icon canvas.
enum DockIcon {
    @MainActor private static var base: NSImage?
    @MainActor private static var showing = false

    @MainActor
    static func set(recording: Bool) {
        guard NSApp != nil, NSApp.isRunning, recording != showing else { return }
        showing = recording
        if recording {
            if base == nil { base = NSImage(named: NSImage.applicationIconName) }
            guard let b = base else { return }
            NSApp.applicationIconImage = recordingImage(base: b)
        } else {
            NSApp.applicationIconImage = nil          // back to the bundle's icon
        }
    }

    static func recordingImage(base: NSImage, size: CGFloat = 512) -> NSImage {
        NSImage(size: NSSize(width: size, height: size), flipped: false) { r in
            base.draw(in: r)
            guard let ctx = NSGraphicsContext.current?.cgContext else { return true }
            let s = r.width / 1024
            let c = CGPoint(x: 800 * s, y: 810 * s)
            let cs = CGColorSpaceCreateDeviceRGB()
            let red = CGColor(red: 1, green: 0.23, blue: 0.31, alpha: 1)
            if let g = CGGradient(colorsSpace: cs, colors: [red.copy(alpha: 0.55)!, red.copy(alpha: 0)!] as CFArray,
                                  locations: [0, 1]) {
                ctx.drawRadialGradient(g, startCenter: c, startRadius: 0, endCenter: c, endRadius: 78 * s, options: [])
            }
            ctx.setFillColor(red)
            ctx.fillEllipse(in: CGRect(x: c.x - 34 * s, y: c.y - 34 * s, width: 68 * s, height: 68 * s))
            ctx.setFillColor(CGColor(red: 1, green: 1, blue: 1, alpha: 0.55))
            ctx.fillEllipse(in: CGRect(x: c.x - 18 * s, y: c.y + 4 * s, width: 22 * s, height: 18 * s))
            return true
        }
    }
}
