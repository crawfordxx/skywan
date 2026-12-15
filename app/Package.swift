// swift-tools-version: 6.0
// Skywan macOS client. Builds with Command Line Tools only (no Xcode):
//   swift build && swift test
import Foundation
import PackageDescription

let v5: [SwiftSetting] = [.swiftLanguageMode(.v5)]

// With Command Line Tools only, swift-testing's Testing.framework lives outside
// the default search path. Add it when present (no-op under full Xcode).
let cltFrameworks = "/Library/Developer/CommandLineTools/Library/Developer/Frameworks"
let hasCLTTesting = FileManager.default.fileExists(atPath: cltFrameworks + "/Testing.framework")
// The CLT copy of _Testing_Foundation ships without a module, so the
// Testing+Foundation cross-import overlay is turned off.
let testSwift: [SwiftSetting] = v5 + (hasCLTTesting
    ? [.unsafeFlags(["-F", cltFrameworks, "-Xfrontend", "-disable-cross-import-overlays"])] : [])
let testLink: [LinkerSetting] = hasCLTTesting ? [.unsafeFlags(["-F", cltFrameworks, "-Xlinker", "-rpath", "-Xlinker", cltFrameworks])] : []

let package = Package(
    name: "Skywan",
    platforms: [.macOS(.v14)],
    products: [
        .library(name: "SkywanCore", targets: ["SkywanCore"]),
        .library(name: "SkywanClient", targets: ["SkywanClient"]),
        .executable(name: "SkywanApp", targets: ["SkywanApp"]),
        .executable(name: "skywan-client", targets: ["skywan-client"]),
        .executable(name: "FixtureApp", targets: ["FixtureApp"]),
    ],
    targets: [
        // Pure Foundation: protocol, parser, mapping, event planning, kill switch.
        .target(name: "SkywanCore", swiftSettings: v5),
        // macOS frameworks: capture, audio, executor, input tap, overlay, session.
        .target(
            name: "SkywanClient",
            dependencies: ["SkywanCore"],
            swiftSettings: v5,
            linkerSettings: [
                .linkedFramework("ScreenCaptureKit"),
                .linkedFramework("AVFoundation"),
                .linkedFramework("ApplicationServices"),
                .linkedFramework("AppKit"),
                .linkedFramework("Carbon"),
            ]
        ),
        .executableTarget(
            name: "SkywanApp",
            dependencies: ["SkywanCore", "SkywanClient"],
            swiftSettings: v5,
            linkerSettings: [.linkedFramework("Carbon"), .linkedFramework("Security")]
        ),
        .executableTarget(name: "skywan-client", dependencies: ["SkywanCore", "SkywanClient"], swiftSettings: v5),
        .executableTarget(name: "FixtureApp", swiftSettings: v5),
        .testTarget(name: "SkywanAppTests", dependencies: ["SkywanApp"], swiftSettings: testSwift, linkerSettings: testLink),
        .testTarget(name: "SkywanCoreTests", dependencies: ["SkywanCore"], swiftSettings: testSwift, linkerSettings: testLink),
        .testTarget(
            name: "SkywanClientTests", dependencies: ["SkywanCore", "SkywanClient"],
            swiftSettings: testSwift, linkerSettings: testLink),
    ]
)
