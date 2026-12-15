import Foundation
import Security

public enum KeychainWrite {
    public static func save(update: () -> OSStatus, insert: () -> OSStatus) -> Bool {
        let status = update()
        if status == errSecItemNotFound { return insert() == errSecSuccess }
        return status == errSecSuccess
    }
}

/// Where API keys pasted in Skywan live: a private file in the app's support
/// folder (`~/.skywan/keys-<service>.json`, mode 0600), not the Keychain. The
/// Keychain asks for permission whenever another tool (a CLI, an older build)
/// made the item, and that prompt got in the way; a file the app owns never
/// does. Keys are only read to hand them to the brain the app starts, never
/// shown in the UI. `SKYWAN_KEYCHAIN_SERVICE` names a separate file for tests.
public enum KeychainStore {
    public static var service = ProcessInfo.processInfo.environment["SKYWAN_KEYCHAIN_SERVICE"] ?? "ai.skywan.app"
    private static let lock = NSLock()

    private static var file: URL {
        let base = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".skywan")
        try? FileManager.default.createDirectory(at: base, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        return base.appendingPathComponent("keys-\(service).json")
    }

    private static func load() -> [String: String] {
        guard let data = try? Data(contentsOf: file), let dict = try? JSONDecoder().decode([String: String].self, from: data) else { return [:] }
        return dict
    }

    private static func store(_ dict: [String: String]) -> Bool {
        lock.lock(); defer { lock.unlock() }
        guard let data = try? JSONEncoder().encode(dict) else { return false }
        do {
            try data.write(to: file, options: .atomic)
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)
            return true
        } catch { return false }
    }

    @discardableResult
    public static func save(_ value: String, account: String) -> Bool {
        var d = load(); d[account] = value; return store(d)
    }

    /// Only for handing the key to the brain process the app starts; never shown in the UI.
    public static func read(account: String) -> String? {
        let v = load()[account]; return (v?.isEmpty == false) ? v : nil
    }

    public static func has(account: String) -> Bool { load()[account]?.isEmpty == false }

    @discardableResult
    public static func delete(account: String) -> Bool {
        var d = load(); let had = d.removeValue(forKey: account) != nil; return store(d) && had
    }

    /// The keys for `accounts` that are saved, as env var name -> value.
    public static func keys(for accounts: [String], read: (String) -> String? = KeychainStore.read) -> [String: String] {
        var out: [String: String] = [:]
        for a in accounts { if let v = read(a), !v.isEmpty { out[a] = v } }
        return out
    }
}
