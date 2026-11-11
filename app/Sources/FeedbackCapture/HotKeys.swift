import Carbon
import Foundation

/// System-wide hotkeys via Carbon. Needs no extra permissions.
final class HotKeys {
    private var refs: [EventHotKeyRef?] = []
    private static var handlers: [UInt32: () -> Void] = [:]
    private static var installed = false

    func register(keyCode: UInt32, modifiers: UInt32, id: UInt32, handler: @escaping () -> Void) {
        HotKeys.installIfNeeded()
        HotKeys.handlers[id] = handler
        var ref: EventHotKeyRef?
        let hkID = EventHotKeyID(signature: OSType(0x46434150), id: id) // 'FCAP'
        RegisterEventHotKey(keyCode, modifiers, hkID, GetApplicationEventTarget(), 0, &ref)
        refs.append(ref)
    }

    private static func installIfNeeded() {
        guard !installed else { return }
        installed = true
        var spec = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        InstallEventHandler(GetApplicationEventTarget(), { _, event, _ in
            var hk = EventHotKeyID()
            GetEventParameter(event, EventParamName(kEventParamDirectObject), EventParamType(typeEventHotKeyID),
                              nil, MemoryLayout<EventHotKeyID>.size, nil, &hk)
            let id = hk.id
            DispatchQueue.main.async { HotKeys.handlers[id]?() }
            return noErr
        }, 1, &spec, nil, nil)
    }
}

enum Keys {
    static let r: UInt32 = 15
    static let m: UInt32 = 46
    static let ctrlOptCmd = UInt32(controlKey | optionKey | cmdKey)
}
