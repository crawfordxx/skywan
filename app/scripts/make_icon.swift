#!/usr/bin/env swift
// Generate Skywan's macOS AppIcon.icns: the Blossom (six translucent petals
// on the indigo → cyan gradient, a bright core) on a midnight squircle, the
// same mark the Dock tile draws at rest (BlossomDockTile.swift, idle).
//
// Usage: swift app/scripts/make_icon.swift [output.icns]
//   SKYWAN_ICON_PREVIEW=/tmp/icon.png also keeps the 512 px render.
import AppKit
import CoreGraphics
import Foundation

let outPath = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "app/Resources/AppIcon.icns"

func color(_ hex: UInt32, _ alpha: CGFloat = 1.0) -> CGColor {
    CGColor(
        colorSpace: CGColorSpace(name: CGColorSpace.sRGB)!,
        components: [
            CGFloat((hex >> 16) & 0xFF) / 255.0,
            CGFloat((hex >> 8) & 0xFF) / 255.0,
            CGFloat(hex & 0xFF) / 255.0,
            alpha,
        ]
    )!
}

func mix(_ a: UInt32, _ b: UInt32, _ t: Double) -> UInt32 {
    func ch(_ shift: UInt32) -> UInt32 {
        let x = Double((a >> shift) & 0xFF), y = Double((b >> shift) & 0xFF)
        return UInt32((x + (y - x) * t).rounded())
    }
    return (ch(16) << 16) | (ch(8) << 8) | ch(0)
}

// Accent stops, kept in step with Theme.Palette.Accent.
let indigo: UInt32 = 0x5A5CF0, indigoHi: UInt32 = 0x8B8CFF, blue: UInt32 = 0x3B82F6
let cyan: UInt32 = 0x22D3EE, cyanDeep: UInt32 = 0x0E9CBF
let petals = 6

func drawIcon(size px: Int) -> NSBitmapImageRep {
    let s = CGFloat(px)
    let small = px <= 32
    let rep = NSBitmapImageRep(
        bitmapDataPlanes: nil,
        pixelsWide: px,
        pixelsHigh: px,
        bitsPerSample: 8,
        samplesPerPixel: 4,
        hasAlpha: true,
        isPlanar: false,
        colorSpaceName: .deviceRGB,
        bytesPerRow: 0,
        bitsPerPixel: 0
    )!
    rep.size = NSSize(width: s, height: s)

    NSGraphicsContext.saveGraphicsState()
    let ctx = NSGraphicsContext(bitmapImageRep: rep)!.cgContext
    let cs = CGColorSpace(name: CGColorSpace.sRGB)!

    // Flip to top-left origin so the geometry matches SwiftUI and the Dock tile.
    ctx.translateBy(x: 0, y: s)
    ctx.scaleBy(x: 1, y: -1)

    // Standard macOS Big Sur+ icon inset (~9.7% margin), continuous rounded rect.
    let inset = s * (100.0 / 1024.0)
    let box = CGRect(x: inset, y: inset, width: s - 2 * inset, height: s - 2 * inset)
    let radius = box.width * 0.225
    let squircle = CGPath(roundedRect: box, cornerWidth: radius, cornerHeight: radius, transform: nil)

    // Outer elevation shadow, then the tile.
    ctx.saveGState()
    ctx.setShadow(offset: CGSize(width: 0, height: -s * 0.018), blur: s * 0.032, color: color(0x000000, 0.32))
    ctx.addPath(squircle)
    ctx.setFillColor(color(0x0E1222))
    ctx.fillPath()
    ctx.restoreGState()

    ctx.saveGState()
    ctx.addPath(squircle)
    ctx.clip()

    // Midnight gradient background.
    let bgGrad = CGGradient(
        colorsSpace: cs,
        colors: [color(0x1C2344), color(0x121730), color(0x0B0E1A)] as CFArray,
        locations: [0.0, 0.55, 1.0]
    )!
    ctx.drawLinearGradient(
        bgGrad,
        start: CGPoint(x: box.minX, y: box.minY),
        end: CGPoint(x: box.maxX, y: box.maxY),
        options: []
    )

    let c = CGPoint(x: box.midX, y: box.midY)

    // Ambient indigo → cyan glow behind the blossom (the resting glow of the Dock tile).
    if !small {
        let glowGrad = CGGradient(
            colorsSpace: cs,
            colors: [color(indigo, 0.16), color(blue, 0.064), color(cyan, 0.0)] as CFArray,
            locations: [0.0, 0.5, 1.0]
        )!
        ctx.drawRadialGradient(
            glowGrad,
            startCenter: c,
            startRadius: 0,
            endCenter: c,
            endRadius: box.width * 0.62,
            options: []
        )
    }

    // Six petals around the centre: the same orbit and radius as the Dock tile.
    let orbit = s * 0.17
    let pr = s * (small ? 0.14 : 0.13)
    let alpha: CGFloat = small ? 0.85 : 0.58
    for i in 0..<petals {
        let t = Double(i) / Double(petals - 1)
        let a = -CGFloat.pi / 2 + CGFloat(i) * 2 * .pi / CGFloat(petals)
        let pc = CGPoint(x: c.x + orbit * cos(a), y: c.y + orbit * sin(a))
        let g = CGGradient(
            colorsSpace: cs,
            colors: [color(mix(indigoHi, cyan, t), alpha), color(mix(indigo, cyanDeep, t), alpha * 0.92), color(mix(indigo, cyanDeep, t), 0)] as CFArray,
            locations: [0.0, 0.78, 1.0]
        )!
        ctx.drawRadialGradient(
            g,
            startCenter: pc,
            startRadius: 0,
            endCenter: pc,
            endRadius: pr,
            options: []
        )
        if !small {
            // A faint edge so each petal reads as a petal.
            ctx.setStrokeColor(color(0xFFFFFF, 0.07))
            ctx.setLineWidth(max(1, s * 0.006))
            ctx.strokeEllipse(in: CGRect(x: pc.x - pr * 0.92, y: pc.y - pr * 0.92, width: pr * 1.84, height: pr * 1.84))
        }
    }

    // Core: a bright centre.
    let coreR = s * (small ? 0.055 : 0.035)
    ctx.setFillColor(color(0xFFFFFF, small ? 0.95 : 0.55))
    ctx.fillEllipse(in: CGRect(x: c.x - coreR, y: c.y - coreR, width: 2 * coreR, height: 2 * coreR))

    // Glass rim.
    ctx.addPath(squircle)
    ctx.setStrokeColor(color(0xFFFFFF, 0.14))
    ctx.setLineWidth(max(1.0, s * 0.008))
    ctx.strokePath()

    ctx.restoreGState()  // unclip squircle
    NSGraphicsContext.restoreGraphicsState()
    return rep
}

let fm = FileManager.default
let tmpDir = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("Skywan-\(ProcessInfo.processInfo.processIdentifier).iconset")
try? fm.removeItem(at: tmpDir)
try fm.createDirectory(at: tmpDir, withIntermediateDirectories: true)

// iconset names: icon_<pt>x<pt>.png and the 2x variant with an "@2x" suffix.
let specs: [(String, Int)] = [16, 32, 128, 256, 512].flatMap { pt in
    [1, 2].map { scale in ("icon_\(pt)x\(pt)\(scale == 2 ? "@" + "2x" : "").png", pt * scale) }
}

for (name, px) in specs {
    let rep = drawIcon(size: px)
    let data = rep.representation(using: .png, properties: [:])!
    try data.write(to: tmpDir.appendingPathComponent(name))
}

let outURL = URL(fileURLWithPath: outPath)
try fm.createDirectory(at: outURL.deletingLastPathComponent(), withIntermediateDirectories: true)

let proc = Process()
proc.executableURL = URL(fileURLWithPath: "/usr/bin/iconutil")
proc.arguments = ["-c", "icns", tmpDir.path, "-o", outURL.path]
try proc.run()
proc.waitUntilExit()
guard proc.terminationStatus == 0 else {
    fputs("iconutil failed with status \(proc.terminationStatus)\n", stderr)
    exit(1)
}

// Keep a 512px preview copy only if SKYWAN_ICON_PREVIEW is set.
if let preview = ProcessInfo.processInfo.environment["SKYWAN_ICON_PREVIEW"], !preview.isEmpty {
    try? fm.removeItem(atPath: preview)
    try fm.copyItem(at: tmpDir.appendingPathComponent("icon_512x512.png"), to: URL(fileURLWithPath: preview))
}

try? fm.removeItem(at: tmpDir)
print("wrote \(outURL.path)")
