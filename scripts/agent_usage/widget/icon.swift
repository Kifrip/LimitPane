// Draws the app icon: the panel's own limit bars. Usage: swift icon.swift <folder.iconset>
import AppKit

func draw(_ pixels: Int, _ path: String) throws {
    let map = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels, bitsPerSample: 8,
                               samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
                               bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: map)
    let scale = NSAffineTransform()
    scale.scale(by: CGFloat(pixels) / 1024)
    scale.concat()
    let plate = NSBezierPath(roundedRect: NSRect(x: 100, y: 100, width: 824, height: 824), xRadius: 185, yRadius: 185)
    NSGradient(starting: NSColor(white: 0.24, alpha: 1), ending: NSColor(white: 0.10, alpha: 1))!.draw(in: plate, angle: -90)
    for (index, (share, color)) in [(0.85, NSColor.systemGreen), (0.6, .systemOrange), (0.35, .systemRed)].enumerated() {
        let track = NSRect(x: 230, y: 640 - CGFloat(index) * 180, width: 564, height: 96)
        NSColor(white: 1, alpha: 0.16).setFill()
        NSBezierPath(roundedRect: track, xRadius: 48, yRadius: 48).fill()
        color.setFill()
        let part = NSRect(x: track.minX, y: track.minY, width: track.width * share, height: track.height)
        NSBezierPath(roundedRect: part, xRadius: 48, yRadius: 48).fill()
    }
    NSGraphicsContext.restoreGraphicsState()
    try map.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: path))
}

let folder = CommandLine.arguments[1]
for size in [16, 32, 128, 256, 512] {
    try draw(size, "\(folder)/icon_\(size)x\(size).png")
    try draw(size * 2, "\(folder)/icon_\(size)x\(size)@2x.png")
}
