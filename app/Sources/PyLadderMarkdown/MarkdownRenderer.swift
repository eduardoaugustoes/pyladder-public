import AppKit
import Foundation

/// Renders Markdown to styled text for the preview pane.
///
/// Uses Foundation's own Markdown parser — no dependency — which handles
/// headings, emphasis, lists, blockquotes, fenced code blocks with a language,
/// links, and tables.
///
/// What the parser does **not** do is lay anything out: it returns one
/// continuous run of characters with `presentationIntent` describing the block
/// each belongs to, so "# Title" followed by a paragraph arrives as
/// `TitleSome text` with no separation at all. Reconstructing the blocks — the
/// newlines, the indentation, the bullet markers — is this type's actual job,
/// and it is why the preview is built from intents rather than by asking for an
/// attributed string and hoping.
@MainActor
public struct MarkdownRenderer {

    /// Render Markdown source for display.
    ///
    /// Never throws: a malformed document must still show something, because a
    /// preview that vanishes while you type an unclosed fence is worse than one
    /// that renders the fence literally.
    public init() {}

    public func render(_ markdown: String) -> NSAttributedString {
        rendered(markdown).text
    }

    /// The rendered document, and where each block landed in it.
    ///
    /// One pass produces both. `SourceAnchors` needs to know where a block
    /// starts on screen, and computing that separately would mean a second copy
    /// of the separator and marker arithmetic — which would drift from this one
    /// and point the scroll at the wrong place. So the offsets are recorded
    /// while the text is being built, and there is only ever one of them.
    func rendered(
        _ markdown: String
    ) -> (text: NSAttributedString, blocks: [(character: Int, text: String)]) {
        let options = AttributedString.MarkdownParsingOptions(
            allowsExtendedAttributes: true,
            interpretedSyntax: .full,
            failurePolicy: .returnPartiallyParsedIfPossible
        )

        guard let parsed = try? AttributedString(markdown: markdown, options: options) else {
            let fallback = NSAttributedString(
                string: markdown,
                attributes: [.font: Self.bodyFont, .foregroundColor: NSColor.labelColor]
            )
            return (fallback, [])
        }

        let output = NSMutableAttributedString()
        var offsets: [(character: Int, text: String)] = []
        var previous: Block?

        var index = 0
        let all = Self.blocks(of: parsed)

        while index < all.count {
            let block = all[index]

            // A table is emitted whole: every consecutive block sharing its
            // table identity collapses into one attachment.
            if let tableIdentity = block.tableIdentity {
                var group: [Block] = []
                while index < all.count, all[index].tableIdentity == tableIdentity {
                    group.append(all[index])
                    index += 1
                }
                if let table = table(from: group) {
                    appendSeparator(to: output, between: previous, and: block)
                    let start = output.length
                    output.append(NSAttributedString(
                        attachment: TableAttachment(table: table)
                    ))
                    offsets.append((
                        character: start,
                        text: group.first?.fragments.map(\.text).joined() ?? ""
                    ))
                    previous = block
                }
                continue
            }

            appendSeparator(to: output, between: previous, and: block)
            // Recorded after the separator and before the marker, so the anchor
            // is the first character of the block's own text.
            let start = output.length
            output.append(styled(block))
            offsets.append((
                character: start,
                text: block.fragments.map(\.text).joined()
            ))
            previous = block
            index += 1
        }

        return (output, offsets)
    }

    // MARK: Block grouping

    /// One block of the document: a paragraph, a heading, a list item, a table
    /// cell, a code block.
    ///
    /// This type is the whole fix. Foundation hands back *attribute runs*, which
    /// split whenever inline styling changes — `a **b** c` is three runs of one
    /// paragraph. Rendering run-by-run made an inline span look exactly like a
    /// new block, so emphasis broke paragraphs apart. Grouping first means
    /// inline styling can only ever happen *inside* a block, which is the order
    /// every serious Markdown renderer uses and the order CommonMark requires:
    /// block structure takes precedence over inline structure.
    private struct Block {
        /// Innermost intent first, as Foundation supplies it: a table cell
        /// arrives as `[tableCell, tableRow, table]`.
        var intents: [PresentationIntent.IntentType]
        /// The styled pieces of this one block, in order.
        var fragments: [(text: String, inline: InlinePresentationIntent?)]

        /// Identifies the block itself. Two runs of the same paragraph share it;
        /// two cells of one row do not.
        var identity: Int? { intents.first?.identity }

        func has(_ predicate: (PresentationIntent.Kind) -> Bool) -> Bool {
            intents.contains { predicate($0.kind) }
        }

        /// The row this cell sits in, so sibling cells can be told from the first
        /// cell of the next row. `nil` when this block is not in a table.
        var rowIdentity: Int? {
            intents.first {
                if case .tableRow = $0.kind { return true }
                if case .tableHeaderRow = $0.kind { return true }
                return false
            }?.identity
        }

        /// The enclosing block for code, used to tell one fence from the next.
        var tableOrBlockIdentity: Int? { intents.last?.identity }

        /// The column this cell sits in, as the parser reports it. `nil` when
        /// this block is not a table cell.
        var columnIndex: Int? {
            for intent in intents {
                if case .tableCell(let column) = intent.kind { return column }
            }
            return nil
        }

        /// The table this block belongs to, so consecutive cells of one table
        /// can be told from the next table's.
        var tableIdentity: Int? {
            for intent in intents {
                if case .table = intent.kind { return intent.identity }
            }
            return nil
        }

        /// True when this cell sits in the header row rather than the body.
        var isHeaderCell: Bool {
            intents.contains {
                if case .tableHeaderRow = $0.kind { return true }
                return false
            }
        }

        /// The declared columns of the enclosing table, alignment included.
        var tableColumns: [PresentationIntent.TableColumn]? {
            for intent in intents {
                if case .table(let columns) = intent.kind { return columns }
            }
            return nil
        }
    }

    /// Collapse runs into blocks, joining every run that belongs to the same one.
    private static func blocks(of parsed: AttributedString) -> [Block] {
        var blocks: [Block] = []

        for run in parsed.runs {
            let text = String(parsed[run.range].characters)
            guard !text.isEmpty else { continue }
            let intents = run.presentationIntent?.components ?? []
            let fragment = (text: text, inline: run.inlinePresentationIntent)

            if var last = blocks.last, last.identity == intents.first?.identity {
                last.fragments.append(fragment)
                blocks[blocks.count - 1] = last
            } else {
                blocks.append(Block(intents: intents, fragments: [fragment]))
            }
        }

        return blocks
    }

    // MARK: Tables

    /// Assemble the blocks of one table into a grid.
    ///
    /// The parser reports each cell's column index and its row's identity
    /// directly, so the grid is read off rather than inferred by counting — a
    /// counting scheme would miscount the moment a row omitted a cell, which is
    /// exactly what a ragged row does.
    private func table(from blocks: [Block]) -> MarkdownTable? {
        guard let columns = blocks.first?.tableColumns else { return nil }

        let alignments = columns.map { column -> MarkdownTable.Alignment in
            switch column.alignment {
            case .center: return .center
            case .right: return .right
            default: return .left
            }
        }

        var header: [NSAttributedString]?
        var rows: [[NSAttributedString]] = []
        var currentRow: [NSAttributedString] = []
        var currentRowIdentity: Int?
        var currentIsHeader = false

        func flush() {
            guard !currentRow.isEmpty else { return }
            if currentIsHeader {
                header = currentRow
            } else {
                rows.append(currentRow)
            }
            currentRow = []
        }

        for block in blocks {
            guard block.columnIndex != nil else { continue }
            if block.rowIdentity != currentRowIdentity {
                flush()
                currentRowIdentity = block.rowIdentity
                currentIsHeader = block.isHeaderCell
            }
            currentRow.append(styled(block))
        }
        flush()

        return MarkdownTable(alignments: alignments, header: header, rows: rows)
    }

    /// Parse a document and return its first table. Test seam only.
    func parsedTableForTesting(_ markdown: String) -> MarkdownTable? {
        let options = AttributedString.MarkdownParsingOptions(
            allowsExtendedAttributes: true,
            interpretedSyntax: .full,
            failurePolicy: .returnPartiallyParsedIfPossible
        )
        guard let parsed = try? AttributedString(markdown: markdown, options: options) else {
            return nil
        }
        let cells = Self.blocks(of: parsed).filter { $0.columnIndex != nil }
        return table(from: cells)
    }

    // MARK: Block separation

    /// Put back the separation the parser removed.
    ///
    /// The parser reports which block each character belongs to but lays nothing
    /// out, so consecutive blocks arrive touching. What separates them depends on
    /// how they are related: cells of one row sit a tab apart, rows and list
    /// items a newline apart, and anything else a blank line apart.
    ///
    /// Every question here is asked of whole blocks. That is what makes inline
    /// styling incapable of reaching this decision.
    private func appendSeparator(
        to output: NSMutableAttributedString,
        between previous: Block?,
        and current: Block
    ) {
        guard let previous, output.length > 0 else { return }

        // Inside one code block the parser already carries real newlines, and a
        // fence is a single block, so consecutive code blocks are separate ones.
        if previous.has(isCodeBlock) && current.has(isCodeBlock),
           previous.tableOrBlockIdentity == current.tableOrBlockIdentity {
            return
        }

        let separator: String
        if previous.has(isListItem) && current.has(isListItem) {
            separator = "\n"
        } else {
            separator = "\n\n"
        }

        output.append(NSAttributedString(
            string: separator, attributes: [.font: Self.bodyFont]
        ))
    }

    private func isListItem(_ kind: PresentationIntent.Kind) -> Bool {
        if case .listItem = kind { return true }
        return false
    }

    private func isCodeBlock(_ kind: PresentationIntent.Kind) -> Bool {
        if case .codeBlock = kind { return true }
        return false
    }

    private func isTableCell(_ kind: PresentationIntent.Kind) -> Bool {
        if case .tableCell = kind { return true }
        return false
    }

    // MARK: Styling

    /// Style one whole block, then its fragments inside it.
    ///
    /// The block's own attributes are established first and act as the base that
    /// each inline span refines — so a bold word inside a heading stays heading
    /// sized, and a marker or cell tab is emitted once per block rather than
    /// once per styled fragment.
    private func styled(_ block: Block) -> NSAttributedString {
        let (base, prefix) = blockAttributes(block)
        let output = NSMutableAttributedString()

        if !prefix.isEmpty {
            output.append(NSAttributedString(string: prefix, attributes: base))
        }
        for fragment in block.fragments {
            output.append(NSAttributedString(
                string: fragment.text,
                attributes: inlineAttributes(fragment.inline, over: base)
            ))
        }
        return output
    }

    /// The attributes every fragment of this block starts from, and the marker
    /// or indent drawn once ahead of it.
    private func blockAttributes(
        _ block: Block
    ) -> ([NSAttributedString.Key: Any], String) {
        var attributes: [NSAttributedString.Key: Any] = [
            .font: Self.bodyFont,
            .foregroundColor: NSColor.labelColor,
        ]
        var prefix = ""
        let paragraph = NSMutableParagraphStyle()
        paragraph.lineSpacing = 2
        let blocks = block.intents

        for block in blocks {
            switch block.kind {
            case .header(let level):
                attributes[.font] = Self.headingFont(level: level)
                paragraph.paragraphSpacingBefore = 6

            case .codeBlock:
                attributes[.font] = Self.codeFont
                attributes[.foregroundColor] = NSColor.systemTeal
                paragraph.firstLineHeadIndent = 16
                paragraph.headIndent = 16

            case .blockQuote:
                attributes[.foregroundColor] = NSColor.secondaryLabelColor
                attributes[.font] = Self.quoteFont
                paragraph.firstLineHeadIndent = 16
                paragraph.headIndent = 16

            case .listItem(let ordinal):
                // The marker is drawn here because the parser hands over the
                // item's text without it.
                let ordered = blocks.contains {
                    if case .orderedList = $0.kind { return true }
                    return false
                }
                prefix = ordered ? "\(ordinal). " : "•  "
                paragraph.firstLineHeadIndent = 14
                paragraph.headIndent = 28

            default:
                break
            }
        }

        attributes[.paragraphStyle] = paragraph
        return (attributes, prefix)
    }

    /// Refine a block's attributes with one fragment's inline styling.
    ///
    /// Traits are accumulated and the font resolved once at the end. Assigning
    /// `.font` per trait, as this once did, means the last assignment wins:
    /// `***both***` rendered italic-only, and the `code` inside `**bold `code`**`
    /// lost its weight. Deriving from the block's own font is what keeps a bold
    /// word inside a heading at heading size.
    private func inlineAttributes(
        _ inline: InlinePresentationIntent?,
        over base: [NSAttributedString.Key: Any]
    ) -> [NSAttributedString.Key: Any] {
        guard let inline else { return base }
        var attributes = base

        let blockFont = base[.font] as? NSFont ?? Self.bodyFont
        var traits = blockFont.fontDescriptor.symbolicTraits
        if inline.contains(.stronglyEmphasized) { traits.insert(.bold) }
        if inline.contains(.emphasized) { traits.insert(.italic) }

        // Code swaps the family; the traits carry across so bold code stays bold.
        let family = inline.contains(.code) ? Self.codeFont : blockFont
        if inline.contains(.code) {
            attributes[.foregroundColor] = NSColor.systemTeal
        }

        let descriptor = family.fontDescriptor.withSymbolicTraits(traits)
        attributes[.font] = NSFont(descriptor: descriptor, size: family.pointSize) ?? family

        if inline.contains(.strikethrough) {
            attributes[.strikethroughStyle] = NSUnderlineStyle.single.rawValue
        }
        return attributes
    }

    // MARK: Fonts

    private static let bodyFont = NSFont.systemFont(ofSize: 13)
    private static let boldBodyFont = NSFont.boldSystemFont(ofSize: 13)
    private static let codeFont = NSFont.monospacedSystemFont(ofSize: 12, weight: .regular)

    private static var italicBodyFont: NSFont {
        let descriptor = NSFont.systemFont(ofSize: 13).fontDescriptor
            .withSymbolicTraits(.italic)
        return NSFont(descriptor: descriptor, size: 13) ?? bodyFont
    }

    private static var quoteFont: NSFont {
        let descriptor = NSFont.systemFont(ofSize: 13).fontDescriptor
            .withSymbolicTraits(.italic)
        return NSFont(descriptor: descriptor, size: 13) ?? bodyFont
    }

    /// Heading sizes step down but stay readable; an h6 that is smaller than
    /// body text reads as a mistake rather than a heading.
    private static func headingFont(level: Int) -> NSFont {
        let sizes: [CGFloat] = [22, 18, 16, 14, 13, 13]
        let size = sizes[min(max(level - 1, 0), sizes.count - 1)]
        return .systemFont(ofSize: size, weight: .bold)
    }
}
