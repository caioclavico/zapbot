import Cocoa
import SwiftUI

enum Phase: String {
    case idle, checking, confirmation, running, success, blocked, cancelled
}

struct Stage: Identifiable {
    let id: String
    let detail: String
    let steps: [String]
}

let stages = [
    Stage(id: "1. Checagens", detail: "CI, imagens, permissões e espaço", steps: ["authorization", "preflight", "images"]),
    Stage(id: "2. Backup", detail: "Pausa segura, cópia e restauração de teste",
          steps: ["node_maintenance", "jvm_drain", "quiescence", "stop_jvm", "exclusive", "backup", "manifest", "restore_isolated"]),
    Stage(id: "3. Nova versão", detail: "Atualização do Node e da JVM",
          steps: ["update_jvm", "validate_jvm", "update_node"]),
    Stage(id: "4. Validação", detail: "WhatsApp, reabertura e jogo",
          steps: ["validate_whatsapp", "v3_release_gate", "resume", "confirm_open", "validate_game"]),
]

final class DeployModel: ObservableObject {
    @Published var phase: Phase = .idle
    @Published var label = "Aguardando a versão preparada"
    @Published var revision = ""
    @Published var message = "Carregando…"
    @Published var reason = ""
    @Published var completed: Set<String> = []
    @Published var focus = ""
    @Published var active = false
    @Published var log: URL?
    let demo = CommandLine.arguments.contains("--demo")
    private var task: Process?
    private var buffer = Data()
    private var terminal = false

    func accept(_ line: Data) {
        guard let object = try? JSONSerialization.jsonObject(with: line),
              let event = object as? [String: Any], let kind = event["kind"] as? String else { return }
        if terminal { return }
        if let value = event["message"] as? String { message = value }
        if let code = event["reason"] as? String { reason = code }
        if let steps = event["steps"] as? [String] { completed = Set(steps) }
        if let status = Phase(rawValue: kind) { phase = status }
        switch kind {
        case "release":
            label = event["label"] as? String ?? "Versão preparada"
            revision = event["revision"] as? String ?? ""
        case "log":
            if let path = event["path"] as? String { log = URL(fileURLWithPath: path) }
        case "progress":
            phase = .running
            focus = event["current"] as? String ?? event["next"] as? String ?? ""
            let nextStage = stages.first { $0.steps.contains(focus) }
            message = nextStage?.detail ?? "Conferindo o resultado da janela."
        case "success", "blocked", "cancelled":
            terminal = true
            focus = ""
        default:
            break
        }
    }

    func consume(_ data: Data) {
        buffer.append(data)
        while let end = buffer.firstIndex(of: 10) {
            accept(Data(buffer[..<end]))
            buffer.removeSubrange(...end)
        }
        if buffer.count > 65_536 { buffer.removeAll() }
    }

    func launch() {
        guard !active else { return }
        terminal = false
        completed = []
        focus = ""
        reason = ""
        phase = .idle
        message = "Carregando…"
        log = nil
        if demo {
            label = "Ginásios e itens · Demonstração"
            revision = "DEMO"
            phase = .running
            completed = Set(stages[0].steps + ["node_maintenance", "jvm_drain", "quiescence", "stop_jvm", "exclusive", "backup"])
            focus = "restore_isolated"
            message = "Mostrando uma janela simulada. Nenhum deploy iniciado."
            return
        }
        guard let worker = Bundle.main.url(forAuxiliaryExecutable: "deploy-backend") else {
            phase = .blocked
            message = "O aplicativo não encontrou o componente de deploy."
            return
        }
        let process = Process()
        let output = Pipe()
        process.executableURL = worker
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        process.standardInput = FileHandle.nullDevice
        buffer.removeAll()
        task = process
        active = true
        // Drain the same pipe on one background queue until EOF. The process
        // can finish before the last line is displayed; EOF orders completion.
        do {
            try process.run()
        } catch {
            active = false
            task = nil
            phase = .blocked
            message = "Não foi possível iniciar as checagens."
            return
        }
        DispatchQueue.global(qos: .utility).async { [weak self] in
            let reader = output.fileHandleForReading
            while let data = try? reader.read(upToCount: 4096), !data.isEmpty {
                DispatchQueue.main.async { self?.consume(data) }
            }
            process.waitUntilExit()
            DispatchQueue.main.async {
                guard let self = self else { return }
                self.active = false
                self.task = nil
                if !self.terminal {
                    self.phase = .blocked
                    self.message = "Sem recibo final. Confira o log e o estado da janela antes de repetir."
                }
            }
        }
    }
}

struct DeployView: View {
    @ObservedObject var state: DeployModel
    var body: some View {
        VStack(alignment: .leading, spacing: 19) {
            HStack(spacing: 12) {
                Image(systemName: "shippingbox.fill").font(.system(size: 27)).foregroundColor(.accentColor)
                VStack(alignment: .leading, spacing: 3) {
                    Text("Deploy Odisseu").font(.title2.bold())
                    Text(state.demo ? "Simulação · sem conexão com a VM" : "Produção · janela supervisionada").foregroundColor(.secondary)
                }
                Spacer()
                if state.active { ProgressView().scaleEffect(0.7).padding(.trailing, 6) }
            }
            VStack(alignment: .leading, spacing: 7) {
                Text(state.label).font(.headline)
                if !state.revision.isEmpty {
                    Text("Revisão   " + state.revision).font(.system(.caption, design: .monospaced)).foregroundColor(.secondary)
                }
            }
            Divider()
            ForEach(stages) { stage in
                let done = stage.steps.allSatisfy { state.completed.contains($0) }
                let current = stage.steps.contains(state.focus) || (stage.id == stages[0].id && [.checking, .confirmation].contains(state.phase))
                HStack(spacing: 12) {
                    Image(systemName: done ? "checkmark.circle.fill" : (current ? "circle.lefthalf.filled" : "circle"))
                        .foregroundColor(done ? .green : (current ? .accentColor : .secondary))
                        .frame(width: 20)
                    VStack(alignment: .leading, spacing: 3) {
                        Text(stage.id).fontWeight(current || done ? .semibold : .regular)
                        Text(stage.detail).font(.caption).foregroundColor(.secondary)
                    }
                    Spacer()
                    if done { Text("Concluído").font(.caption).foregroundColor(.secondary) }
                    else if current { Text("Etapa atual").font(.caption).foregroundColor(.accentColor) }
                }
            }
            Divider()
            VStack(alignment: .leading, spacing: 5) {
                Text(state.message).fontWeight(.medium).fixedSize(horizontal: false, vertical: true)
                    .foregroundColor(state.phase == .blocked ? .red : .primary)
                if !state.reason.isEmpty {
                    Text(state.reason).font(.system(.caption, design: .monospaced)).foregroundColor(.secondary)
                }
            }
            HStack {
                if let path = state.log { Button("Abrir log") { NSWorkspace.shared.activateFileViewerSelecting([path]) } }
                Spacer()
                if state.phase == .cancelled && !state.active { Button("Verificar de novo") { state.launch() } }
            }
        }
        .padding(26)
        .frame(minWidth: 490, idealWidth: 520, minHeight: 470)
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
    let model = DeployModel()
    var window: NSWindow?
    func applicationDidFinishLaunching(_ notification: Notification) {
        let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 520, height: 490),
                         styleMask: [.titled, .closable, .miniaturizable], backing: .buffered, defer: false)
        w.title = "Deploy Odisseu"
        w.delegate = self
        w.contentView = NSHostingView(rootView: DeployView(state: model))
        w.center()
        w.makeKeyAndOrderFront(nil)
        window = w
        NSApp.activate(ignoringOtherApps: true)
        model.launch()
    }
    func windowShouldClose(_ sender: NSWindow) -> Bool {
        if model.active {
            sender.miniaturize(nil)
            return false
        }
        return true
    }
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        model.active ? .terminateCancel : .terminateNow
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
