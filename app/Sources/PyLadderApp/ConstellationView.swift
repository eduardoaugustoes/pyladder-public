import PyLadderKit
import SwiftUI

// MARK: - Progress screen (Review dashboard | Constellation)

/// The Progress tab: three lenses on the same data. "Review" (default) is the
/// Anki-style memory dashboard — what's fading, how durable, how active.
/// "Memory" is the stability screen: why the mastered count moves when it does.
/// "Map" is the skill constellation. Review leads because the app's whole stance
/// is review-before-climb.
struct ProgressScreen: View {
    let sidecar: any Sidecar
    @State private var lens: Lens = .review

    enum Lens: String, CaseIterable {
        case review = "Review", memory = "Memory", map = "Map"
    }

    var body: some View {
        VStack(spacing: 0) {
            Picker("", selection: $lens) {
                ForEach(Lens.allCases, id: \.self) { Text($0.rawValue).tag($0) }
            }
            .pickerStyle(.segmented)
            .frame(width: 300)
            .padding(.top, 16).padding(.bottom, 8)

            switch lens {
            case .review: ReviewDashboardView(sidecar: sidecar)
            case .memory: StabilityScreen(sidecar: sidecar)
            case .map: ConstellationView(sidecar: sidecar)
            }
        }
    }
}

// MARK: - The skill constellation

/// The Progress screen's star-map: every atom is a star, positioned by
/// prerequisite depth (left → right) and clustered into its domain band. Edges
/// are the prerequisite "roads"; a node's colour is its mastery state and its
/// glow is its FSRS stability, so mastered-but-fading skills visibly dim.
///
/// Rendered in one `Canvas` for the edges+glow (cheap, hundreds of nodes) with a
/// selection overlay on top. The layout is computed once per data load.
struct ConstellationView: View {
    let sidecar: any Sidecar

    @State private var constellation: Constellation?
    @State private var layout: ConstellationLayout?
    @State private var selected: ConstellationNode?
    @State private var loadError: String?

    var body: some View {
        Group {
            if let layout, let constellation {
                loaded(layout: layout, constellation: constellation)
            } else if let loadError {
                errorState(loadError)
            } else {
                ProgressView("Charting your constellation…")
                    .controlSize(.large)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .task { await load() }
    }

    private func loaded(layout: ConstellationLayout, constellation: Constellation) -> some View {
        VStack(spacing: 0) {
            ConstellationLegend(constellation: constellation)
                .padding(.horizontal, 24).padding(.top, 20).padding(.bottom, 12)

            ScrollView([.horizontal, .vertical]) {
                ConstellationCanvas(layout: layout, selected: $selected)
                    .frame(width: layout.size.width, height: layout.size.height)
                    .padding(40)
            }
            // The detail bar is an OVERLAY, not a layout sibling: selecting a node
            // must not reflow the ScrollView (which shifted the Canvas out from
            // under the tap targets, so only the first click ever landed).
            .overlay(alignment: .bottom) {
                if let selected {
                    NodeDetailBar(node: selected)
                        .transition(.move(edge: .bottom).combined(with: .opacity))
                }
            }
        }
        .background(ConstellationPalette.space)
    }

    private func errorState(_ message: String) -> some View {
        VStack(spacing: 10) {
            Image(systemName: "sparkles").font(.system(size: 40))
                .foregroundStyle(.secondary)
            Text("Couldn't load the constellation").font(.headline)
            Text(message).font(.caption).foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func load() async {
        do {
            let data = try await sidecar.constellation(now: Date())
            let computed = ConstellationLayout(constellation: data)
            await MainActor.run {
                self.constellation = data
                self.layout = computed
            }
        } catch {
            await MainActor.run { self.loadError = "\(error)" }
        }
    }
}

// MARK: - Layout (depth × category → points)

/// Precomputes a screen position for every node: x by prerequisite depth,
/// y stacked within the node's category band. Deterministic and pure.
struct ConstellationLayout {
    struct Placed: Identifiable {
        let node: ConstellationNode
        let point: CGPoint
        var id: Int { node.atomID }
    }

    let placed: [Placed]
    let positions: [Int: CGPoint]   // atomID → point (for edge drawing)
    let size: CGSize
    let bandLabels: [(label: String, y: CGFloat)]

    private static let columnWidth: CGFloat = 96
    private static let rowHeight: CGFloat = 44
    private static let bandGap: CGFloat = 34

    init(constellation: Constellation) {
        // Group by category (bands), ordered by descending size so the biggest
        // domains anchor the top of the map.
        let byCategory = Dictionary(grouping: constellation.nodes, by: \.category)
        let orderedCategories = byCategory.keys.sorted {
            (byCategory[$0]?.count ?? 0) > (byCategory[$1]?.count ?? 0)
        }

        var placed: [Placed] = []
        var positions: [Int: CGPoint] = [:]
        var bandLabels: [(String, CGFloat)] = []
        var maxDepth = 0
        var cursorY: CGFloat = 0

        for category in orderedCategories {
            let nodes = (byCategory[category] ?? []).sorted {
                ($0.depth, $0.difficulty, $0.atomID) < ($1.depth, $1.difficulty, $1.atomID)
            }
            bandLabels.append((category, cursorY))
            // Within a band, stack same-depth nodes vertically so a column can hold
            // several atoms of the same tier without overlapping.
            var rowInColumn: [Int: Int] = [:]
            var bandRows = 1
            for node in nodes {
                let row = rowInColumn[node.depth, default: 0]
                rowInColumn[node.depth] = row + 1
                bandRows = max(bandRows, row + 1)
                let x = CGFloat(node.depth) * Self.columnWidth + Self.columnWidth / 2
                let y = cursorY + CGFloat(row) * Self.rowHeight + Self.rowHeight / 2
                let point = CGPoint(x: x, y: y)
                placed.append(Placed(node: node, point: point))
                positions[node.atomID] = point
                maxDepth = max(maxDepth, node.depth)
            }
            cursorY += CGFloat(bandRows) * Self.rowHeight + Self.bandGap
        }

        self.placed = placed
        self.positions = positions
        self.bandLabels = bandLabels.map { ($0.0, $0.1) }
        self.size = CGSize(
            width: CGFloat(maxDepth + 1) * Self.columnWidth,
            height: cursorY
        )
    }
}

// MARK: - Canvas rendering

private struct ConstellationCanvas: View {
    let layout: ConstellationLayout
    @Binding var selected: ConstellationNode?

    var body: some View {
        ZStack(alignment: .topLeading) {
            // Edges + glow + stars, drawn in one Canvas for performance.
            Canvas { context, _ in
                // 1. Edges (prerequisite "roads") — faint lines behind the stars.
                for placed in layout.placed {
                    for prereqID in placed.node.prerequisites {
                        guard let from = layout.positions[prereqID] else { continue }
                        var path = Path()
                        path.move(to: from)
                        path.addLine(to: placed.point)
                        context.stroke(
                            path,
                            with: .color(ConstellationPalette.edge),
                            lineWidth: 1
                        )
                    }
                }
                // 2. Stars — glow ring scaled by stability, then the core dot.
                for placed in layout.placed {
                    let color = ConstellationPalette.color(for: placed.node.state)
                    let glow = min(1.0, placed.node.stability / 12.0)
                    if glow > 0.05 {
                        let r = 10 + glow * 12
                        let halo = CGRect(
                            x: placed.point.x - r, y: placed.point.y - r,
                            width: r * 2, height: r * 2
                        )
                        context.fill(
                            Circle().path(in: halo),
                            with: .color(color.opacity(0.15 + 0.15 * glow))
                        )
                    }
                    let dot = CGRect(
                        x: placed.point.x - 6, y: placed.point.y - 6,
                        width: 12, height: 12
                    )
                    context.fill(Circle().path(in: dot), with: .color(color))
                }
                // 3. Selection ring — drawn in the Canvas at the true point, so it
                //    never re-anchors or intercepts taps (the old overlay bug).
                if let selected,
                   let point = layout.positions[selected.atomID] {
                    let ring = CGRect(x: point.x - 11, y: point.y - 11, width: 22, height: 22)
                    context.stroke(
                        Circle().path(in: ring),
                        with: .color(ConstellationPalette.selection),
                        lineWidth: 2
                    )
                }
            }

            // Band labels (category names) down the left gutter.
            ForEach(layout.bandLabels, id: \.label) { band in
                Text(band.label)
                    .font(.system(size: 10, weight: .semibold, design: .rounded))
                    .foregroundStyle(ConstellationPalette.bandLabel)
                    .position(x: -4, y: band.y + 8)
                    .fixedSize()
            }
        }
        .coordinateSpace(name: Self.tapSpace)
        // ONE hit-test surface over the whole map: a tap picks the nearest node
        // within range, else clears the selection. The tap location is read in
        // THIS ZStack's own coordinate space (Self.tapSpace), so it lines up with
        // `layout.placed` regardless of the outer padding or the reflow when the
        // detail bar appears — the earlier `.onTapGesture` read the location in a
        // frame-offset space, so every tap landed ~40pt off and (once the detail
        // bar shifted the layout) never hit again.
        .contentShape(Rectangle())
        .gesture(
            SpatialTapGesture(coordinateSpace: .named(Self.tapSpace))
                .onEnded { value in
                    let location = value.location
                    let hit = layout.placed.min {
                        $0.point.distance(to: location) < $1.point.distance(to: location)
                    }
                    withAnimation(.spring(duration: 0.25)) {
                        if let hit, hit.point.distance(to: location) <= Self.hitRadius {
                            selected = selected?.atomID == hit.node.atomID ? nil : hit.node
                        } else {
                            selected = nil   // tapped empty space → deselect
                        }
                    }
                }
        )
    }

    private static let tapSpace = "constellation-canvas"
    // A generous radius: nodes sit on a ~96×44 grid, so 22pt can't reach a
    // neighbour but comfortably absorbs an imprecise click near a dot.
    private static let hitRadius: CGFloat = 22
}

private extension CGPoint {
    func distance(to other: CGPoint) -> CGFloat {
        let dx = x - other.x, dy = y - other.y
        return (dx * dx + dy * dy).squareRoot()
    }
}

// MARK: - Legend & detail

private struct ConstellationLegend: View {
    let constellation: Constellation

    private var totals: (mastered: Int, learning: Int, inProgress: Int, total: Int) {
        var m = 0, l = 0, ip = 0
        for n in constellation.nodes {
            switch n.state {
            case .mastered: m += 1
            case .learning: l += 1
            case .inProgress: ip += 1
            default: break
            }
        }
        return (m, l, ip, constellation.nodes.count)
    }

    var body: some View {
        let t = totals
        HStack(spacing: 18) {
            Text("Your constellation")
                .font(.system(size: 18, weight: .heavy, design: .rounded))
                .foregroundStyle(ConstellationPalette.bandLabel)
            Spacer()
            swatch(.mastered, "\(t.mastered) mastered")
            swatch(.learning, "\(t.learning) learning")
            swatch(.inProgress, "\(t.inProgress) in progress")
            Text("\(t.total) stars")
                .font(.system(size: 11, weight: .semibold, design: .rounded))
                .foregroundStyle(.secondary)
        }
    }

    private func swatch(_ state: ConstellationNode.State, _ label: String) -> some View {
        HStack(spacing: 5) {
            Circle().fill(ConstellationPalette.color(for: state)).frame(width: 9, height: 9)
            Text(label).font(.system(size: 11, weight: .medium, design: .rounded))
                .foregroundStyle(.secondary)
        }
    }
}

private struct NodeDetailBar: View {
    let node: ConstellationNode

    var body: some View {
        HStack(spacing: 14) {
            Circle().fill(ConstellationPalette.color(for: node.state)).frame(width: 12, height: 12)
            VStack(alignment: .leading, spacing: 2) {
                Text(node.rule).font(.system(size: 13, weight: .bold, design: .monospaced))
                Text("\(node.category) · difficulty \(node.difficulty) · \(node.state.rawValue)")
                    .font(.system(size: 11)).foregroundStyle(.secondary)
            }
            Spacer()
            if node.stability > 0 {
                Text(String(format: "retention %.1fd", node.stability))
                    .font(.system(size: 11, weight: .semibold, design: .rounded))
                    .foregroundStyle(.secondary)
            }
        }
        .padding(.horizontal, 24).padding(.vertical, 14)
        .background(.ultraThinMaterial)
    }
}

// MARK: - Palette

private enum ConstellationPalette {
    static let space = Color(red: 0.04, green: 0.05, blue: 0.09)
    static let edge = Color.white.opacity(0.08)
    static let bandLabel = Color.white.opacity(0.85)
    static let selection = Color.white.opacity(0.9)

    static func color(for state: ConstellationNode.State) -> Color {
        switch state {
        case .locked: return Color.white.opacity(0.18)
        case .available: return Color(red: 0.45, green: 0.55, blue: 0.75)
        case .inProgress: return Color(red: 0.95, green: 0.7, blue: 0.3)   // amber
        case .learning: return Color(red: 0.4, green: 0.8, blue: 0.55)     // light green
        case .mastered: return Color(red: 0.3, green: 0.95, blue: 0.6)     // bright green
        case .decaying: return Color(red: 0.9, green: 0.45, blue: 0.45)    // fading red
        }
    }
}
