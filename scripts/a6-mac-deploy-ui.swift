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

private let navy = Color(red: 0.08, green: 0.16, blue: 0.28)
private let redPanel = Color(red: 0.72, green: 0.13, blue: 0.23)
private let amber = Color(red: 1.00, green: 0.83, blue: 0.33)
private let parchment = Color(red: 1.00, green: 0.97, blue: 0.89)
private let slateInk = Color(red: 0.26, green: 0.33, blue: 0.43)
private let forest = Color(red: 0.11, green: 0.33, blue: 0.25)

struct DeployView: View {
    @ObservedObject var state: DeployModel

    var icon: NSImage? {
        guard let url = Bundle.main.url(forResource: "Odisseu", withExtension: "png") else { return nil }
        return NSImage(contentsOf: url)
    }

    var header: some View {
        HStack(spacing: 14) {
            if let image = icon {
                Image(nsImage: image).resizable().interpolation(.high)
                    .frame(width: 62, height: 62).accessibilityHidden(true)
            } else {
                Image(systemName: "safari").font(.system(size: 28)).frame(width: 62, height: 62)
                    .foregroundColor(amber).accessibilityHidden(true)
            }
            VStack(alignment: .leading, spacing: 4) {
                Text("ODISSEU").font(.system(size: 25, weight: .black, design: .rounded)).tracking(2.4)
                Text("Central de deploy").font(.subheadline.weight(.semibold)).opacity(0.88)
            }
            Spacer()
            VStack(alignment: .trailing, spacing: 8) {
                Text(state.demo ? "SIMULAÇÃO" : "PRODUÇÃO")
                    .font(.system(.caption2, design: .monospaced).weight(.bold)).tracking(0.8)
                    .padding(.horizontal, 9).padding(.vertical, 5)
                    .foregroundColor(navy).background(Capsule().fill(amber))
                if state.active {
                    ProgressView().controlSize(.small)
                        .colorScheme(.dark).accessibilityLabel("Janela em andamento")
                }
            }
        }
        .foregroundColor(.white)
        .padding(.horizontal, 20).padding(.vertical, 14)
        .background(RoundedRectangle(cornerRadius: 20).fill(redPanel))
    }

    func row(_ stage: Stage, number: Int) -> some View {
        let done = stage.steps.allSatisfy { state.completed.contains($0) }
        let current = stage.steps.contains(state.focus) || (number == 1 && [.checking, .confirmation].contains(state.phase))
        let status = done ? "Concluído" : (current ? "Etapa atual" : "Aguardando")
        let statusColor = done ? forest : navy
        return HStack(spacing: 12) {
            ZStack {
                Circle().fill(done ? forest : (current ? amber : navy.opacity(0.12)))
                    .frame(width: 29, height: 29)
                if done {
                    Image(systemName: "checkmark").font(.system(size: 12, weight: .bold)).foregroundColor(.white)
                } else {
                    Text(String(number)).font(.system(.caption, design: .monospaced).weight(.bold)).foregroundColor(navy)
                }
            }.accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 4) {
                Text(stage.id.dropFirst(3)).fontWeight(.semibold).foregroundColor(navy)
                Text(stage.detail).font(.caption).foregroundColor(slateInk)
            }
            Spacer()
            Text(status).font(.caption.weight(.semibold))
                .foregroundColor(statusColor)
                .padding(.horizontal, 9).padding(.vertical, 5)
                .background(Capsule().fill(done ? forest.opacity(0.13) : (current ? amber : navy.opacity(0.07))))
        }
        .padding(.horizontal, 12).padding(.vertical, 10)
        .background(RoundedRectangle(cornerRadius: 12).fill(current ? amber.opacity(0.19) : Color.white.opacity(0.68)))
        .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(current ? amber : navy.opacity(0.08), lineWidth: 1))
        .accessibilityElement(children: .combine)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 13) {
            header
            VStack(alignment: .leading, spacing: 11) {
                HStack {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("PRÓXIMA VERSÃO").font(.caption2.weight(.bold)).tracking(1.6).foregroundColor(slateInk)
                        Text(state.label).font(.headline).foregroundColor(navy)
                    }
                    Spacer()
                    if !state.revision.isEmpty {
                        Text(state.revision)
                            .font(.system(.caption, design: .monospaced).weight(.semibold))
                            .padding(.horizontal, 9).padding(.vertical, 6)
                            .foregroundColor(navy).background(Capsule().fill(navy.opacity(0.09)))
                            .accessibilityLabel("Revisão " + state.revision)
                    }
                }
                ForEach(stages.indices, id: \.self) { index in
                    row(stages[index], number: index + 1)
                }
                VStack(alignment: .leading, spacing: 5) {
                    Text(state.message).font(.subheadline.weight(.semibold)).fixedSize(horizontal: false, vertical: true)
                        .foregroundColor(state.phase == .blocked ? redPanel : (state.phase == .success ? forest : navy))
                    if !state.reason.isEmpty {
                        Text(state.reason).font(.system(.caption, design: .monospaced)).foregroundColor(slateInk)
                    }
                }.padding(.top, 2)
            }
            .padding(17)
            .background(RoundedRectangle(cornerRadius: 20).fill(parchment))
            HStack {
                if let path = state.log {
                    Button("Abrir log") { NSWorkspace.shared.activateFileViewerSelecting([path]) }
                }
                Spacer()
                if state.phase == .cancelled && !state.active {
                    Button("Verificar de novo") { state.launch() }
                }
            }
            .buttonStyle(.bordered)
            .tint(amber)
        }
        .padding(18)
        .frame(minWidth: 505, idealWidth: 543, minHeight: 490)
        .background(navy)
        .preferredColorScheme(.dark)
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
    let model = DeployModel()
    var window: NSWindow?
    func applicationDidFinishLaunching(_ notification: Notification) {
        let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 543, height: 535),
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
