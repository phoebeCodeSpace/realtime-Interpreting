// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "SystemAudioCapture",
    platforms: [.macOS(.v13)],
    targets: [
        .executableTarget(
            name: "SystemAudioCapture",
            path: ".",
            exclude: ["Package.swift"],
            linkerSettings: [
                .linkedFramework("ScreenCaptureKit"),
                .linkedFramework("AVFoundation"),
                .linkedFramework("CoreMedia"),
            ]
        ),
    ]
)
