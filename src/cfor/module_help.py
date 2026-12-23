"""Structured, user-facing guidance for CFOR query modules."""

from __future__ import annotations


def _entry(summary, how_it_works, useful_for, examples, tips):
    return {
        "summary": summary,
        "how_it_works": how_it_works,
        "useful_for": useful_for,
        "examples": examples,
        "tips": tips,
    }


def _example(title, settings, look_for):
    return {"title": title, "settings": settings, "look_for": look_for}


MODULE_HELP = {
    "outside_money": _entry(
        "Find the committees reporting the most out-of-state funding and inspect the receipts behind each amount.",
        [
            "Simple opens with PACs ranked by outside dollars. Choose Outside share or Transfer leads to reorder the list. Find by name lets you choose one or more committees without looking up IDs elsewhere.",
            "Transfer leads ranks the full value of transfers from Oregon-address committees that received at least $10,000 and 25% of their cash from outside Oregon earlier in the selected period. Change either threshold under Transfer thresholds and list size. The source of the transferred dollars is unverified.",
            "Select an amount for the underlying filings. On a transfer, select the sender’s earlier outside amount to see its contributors. Back to ranking restores the previous list. Advanced opens more filters, reports and charts.",
            "Dates refer to the transaction, inclusive. The initial period starts January 1 of the latest year in the database. Cash and in-kind contributions have separate reports. Only positive, current, complete, nondeleted contributions count.",
            "Outside Oregon combines other US states, DC and territories with international addresses. Miscellaneous receipts, missing geography and contradictory addresses stay unknown. Unknown dollars remain in the denominator.",
            "A contributor filter changes the selected dollars and share. Each denominator includes all sources of the chosen contribution type for the recipient and period. Recipient ranking minimums leave the overview intact. The map and monthly chart cover all sources.",
            "Select an amount to inspect its receipts. Exact source groups use the reported contributor name, committee ID, contributor type and location. Source and city groups can combine different people with matching information.",
            "Money trails use the recipient’s cash report with an Oregon address and an explicit sender committee ID. Compare the sender’s receipts before that day with its funding across the full period. A dash means no qualifying receipts. Compare filings for this day checks committee reports within seven days. Use the receipt ID to find the relevant pair.",
        ],
        ["Comparing committees by funding share and dollars.", "Identifying out-of-state sources that contributed to multiple committees.", "Checking how much outside money a sending committee had received before a transfer."],
        [
            _example("Find PACs receiving transfers worth checking", ["Choose Transfer leads", "Select a transfer amount", "Select the sender’s earlier outside receipts"],
                     "Compare the prior receipts with the transfer date and examine the underlying filings."),
            _example("Compare two committees active on Measure 118", ["Choose Advanced", "Choose Try Measure 118 committees", "Rank by Share", "Open Money trails for Oregon Rebate PAC"],
                     "Compare the rankings. Inspect the Oregon sender’s funding separately and check the linked reports."),
            _example("Find candidates receiving substantial outside support", ["Choose Advanced", "Choose Candidate committee", "Start date 2024-01-01", "End date 2024-12-31", "Election contains 2024 General", "Office or district contains State Representative", "Minimum selected share 40"],
                     "Check the unknown dollars and total raised. Select an outside amount to see individual filings."),
            _example("Look for contributions from one state", ["Choose Advanced", "Select Sources", "Contributor location CA", "Choose a period"],
                     "Select the recipient count for a source to see which committees reported receiving money."),
            _example("Trace earlier funding of a committee", ["Choose Advanced", "Choose Money trails", "Recipient committee type Candidate committee", "Minimum earlier outside dollars 100000"],
                     "Review transfers from committees with at least $100,000 in outside receipts since your start date and before the transfer day."),
        ],
        [
            "Reported mailing addresses cannot establish citizenship, ultimate ownership or misconduct. A vendor’s address does not identify the source of campaign funding.",
            "Gross amounts exclude refunds, loans and expenses. A dollar may appear at several committees. Do not add a sender’s funding to its transfer or infer that particular dollars traveled through it.",
            "Statement filters use the latest approved registration in effect at the end of each transaction day. Missing history can omit receipts. To compare ballot campaigns, enter verified filer IDs and dates. A committee’s entire budget cannot be attributed to one race or measure.",
        ],
    ),
    "rapid_transfers": _entry(
        "Find A to B to C sequences using B’s own transaction dates. Compare each leg with B’s other activity.",
        [
            "Choose up to 366 days statewide or enter one committee ID in any position. All components reported by B must be inside your dates. Counterpart evidence may extend outside them.",
            "B must record a cash contribution from A and a later cash expenditure coded solely as a contribution to C. The second amount must be 50–100% of the first. Ambiguous pairings and conflicting expense purposes are omitted.",
            "For each leg, the percentage uses all of B’s positive current cash contributions or cash expenditures, including noncommittee activity. The window includes seven days before and after the sequence.",
            "Concentrated activity requires at least 20% on each side, both counterpart reports, no split groups and no other amount within 10% on the corresponding side. Check reports first flags overlapping dates, possible reversals or windows extending past the dataset.",
            "Shares, timing, similarity and reporting support affect priority. Similar amounts elsewhere lower it. The highest ranked path represents overlapping payments unless you show individual candidates.",
            "Check the evidence for direct A-to-C contributions within 30 days either side of B’s payment and overlapping candidate names on approved statements. These are context only.",
            "Parallel routes require two or more different middle committees reporting receipts on one date from the same source, each followed by an equal contribution to the same destination. Each route needs all four reports, nonoverlapping dates and no split or reversal flag. Amounts may differ between routes.",
        ],
        ["Tracing a source, intermediary or recipient.", "Checking how often comparable amounts occur around each payment."],
        [
            _example("Compare concentrated transfers", ["Start date 2024-01-01", "End date 2024-12-31", "Choose Concentrated activity"],
                     "Inspect both shares and the purpose of the payment. Ask whether an agreement or a regular schedule explains it."),
            _example("Find competing explanations", ["Enter a committee ID", "Show overlapping candidates individually", "Set maximum days to 14"],
                     "Look for the same report paired with several others. Avoid adding competing paths together."),
            _example("Find parallel routes", ["Use All matches", "Check Only parallel routes", "Leave minimum share at zero"],
                     "Compare fundraising requests, slate mailers and any shared expense agreement. One representative per intermediary is shown for each combination."),
        ],
        ["These percentages measure activity, not the committee’s balance. Timing cannot trace specific funds.",
         "A missing report, corrected date or incomplete period can change the ranking. Check original filings and any relevant refunds."],
    ),
    "contribution_clusters": _entry(
        "Look for individual contributors reporting a common employer, date, amount and recipient.",
        [
            "Choose up to 731 days. An employer search narrows the candidates. Names and employers use the imported normalization.",
            "Each amount must independently reach the minimum number of distinct names. Multiple qualifying amounts for the same employer, recipient and date appear together.",
            "The wider comparison includes individual cash gifts from other employers and below your threshold. High-volume days, repeated names and routine schedules lower priority.",
        ],
        ["Finding groups worth comparing with a public fundraiser.", "Distinguishing a common price point from an isolated group."],
        [
            _example("Search across recipients", ["Set a calendar year", "Minimum names per amount 3", "Choose Focused matches"],
                     "Compare the group with the other individual cash contributions on that day."),
            _example("Check recurrence", ["Enter the employer and recipient", "Select All clusters", "Expand to two years"],
                     "Check for recurring payroll contributions, common events or matching suggested amounts."),
        ],
        ["Similar names can refer to different people. Missing or inconsistent employer information can split groups.",
         "Common timing does not establish reimbursement. Seek independent records and corroboration before making any claim."],
    ),
    "spending_review": _entry(
        "Compare individual payee names with the same committee’s reported roles on payment dates.",
        [
            "Select up to 366 days statewide or 1,830 days for a single committee. Matching uses the full name after case and spacing adjustments.",
            "The approved statement must cover the payment day. Inspect the role and statement identifiers, payment purposes and distinct dates.",
            "The spending share compares the group with that committee’s positive cash expenditures for the period. Reports with reimbursement wording stay separate.",
        ],
        ["Checking recurring payments to a name also listed on a statement.", "Prioritizing payments that account for a large share of spending."],
        [
            _example("Check recurring payments", ["Choose a year", "Minimum payment days 2", "Exclude reimbursement wording"],
                     "Compare the contract, role dates and work performed. Bookkeeping and compliance work can be routine."),
            _example("Review expenses", ["Enter a committee ID", "Include only reimbursement wording"],
                     "Compare receipts and underlying vendors. Avoid counting both an expense and its repayment."),
        ],
        ["A name match alone cannot verify identity. Check statement history, contracts, receipts and approvals.",
         "Gaps and changes in statement coverage can hide relevant payments. Payments for legitimate services can be substantial."],
    ),
    "committee_reconciliation": _entry(
        "Compare both sides of committee cash transfers within a selected date range.",
        [
            "Enter inclusive start and end dates and optionally a committee ID on either side. Set the day window to zero for same-date checks or up to 30 for nearby-date candidates.",
            "Uses Cash Expenditure and Cash Contribution reports from the derived current-version committee ledger, matching directed committee IDs and amounts to the cent.",
            "At least one report must be in the selected range. Counterparts can be outside it within the day window; competing reports outside the range are also checked.",
            "Unique reciprocal pairs take priority. Then two expenditures may explain a single receipt, or two receipts a single expenditure. The entire group must fit in the day window. Competing candidates remain unresolved.",
            "Filter by result status or export CSV. Matching uses all eligible reports before the result-row limit is applied, so a small preview cannot manufacture missing counterparts.",
        ],
        [
            "Checking whether a PAC's reported payment has a corresponding recipient contribution.",
            "Finding recipient contributions whose sender expenditures are not found.",
            "Reviewing duplicate amounts and date differences without assigning the same report to multiple transfers.",
        ],
        [
            _example(
                "Compare both sides for one committee",
                ["Committee ID: 14935", "Start date: 2025-01-01", "End date: 2025-12-31", "Search within this many days: 7", "Results: All results"],
                "Compare expenditure and contribution IDs, dates, and amounts. Different dates need review even when the pair is unique.",
            ),
            _example(
                "Find reports needing follow-up across committees",
                ["Committee ID: blank", "Start date: 2025-10-01", "End date: 2025-10-31", "Results: Opposite report not found"],
                "Check the underlying reports and dataset coverage. Repeat with Multiple possible pairings to review unresolved candidate lists.",
            ),
        ],
        [
            "Missing reports can reflect the search window, incomplete coverage or different identifiers. Check the source before drawing conclusions.",
            "Only cash expenditures and cash contributions with explicit committee IDs, dates and positive amounts qualify. For possible combined groups, compare the parts and payment references. Equal totals alone cannot identify a payment.",
            "Both IDs must appear in the loaded filer data for a match assessment. This does not independently verify PAC classification or registration on a historical date.",
            "The ledger reflects its last build. Rebuild investigation data after importing transactions; current Complete, non-deleted transaction versions are used by modern database builds.",
            "Identical reports are corroboration rather than proof of a transfer's identity. No ambiguous candidate is consumed as a match, even if one candidate has the same date.",
        ],
    ),
    "committee_statement_history": _entry(
        "Search approved Oregon Statement of Organization snapshots and their named roles.",
        [
            "Filter by committee ID or name, person, role, statement type, or effective date.",
            "Use the current-only option for snapshots with no recorded expiration in the extract.",
            "Rows represent person-role entries, so one statement normally appears more than once.",
        ],
        [
            "Reviewing recorded treasurer, signer, director, candidate, or filer histories.",
            "Finding a name recorded on statements for more than one committee.",
            "Checking the election, office, or party fields captured on a committee snapshot.",
        ],
        [
            _example(
                "Review one committee's history",
                ["Committee ID(s): 14935", "Maximum rows: 250"],
                "Order the effective timestamps and compare roles across original, amendment, and discontinuation snapshots.",
            ),
            _example(
                "Find committees sharing a recorded person",
                ["Person name contains: Steve McCoid", "Recorded role: Treasurer"],
                "Compare committee IDs and recorded intervals; verify identity before treating a name match as the same person.",
            ),
        ],
        [
            "Effective and expiration timestamps describe approved snapshots, not the date an underlying change happened.",
            "A repeated name or shared role is a research clue and does not prove common control.",
        ],
    ),
    "address_search": _entry(
        "Find transactions through pieces of the contributor or payee address, "
        "including normalized address text that tolerates common punctuation and "
        "abbreviation differences.",
        [
            "CFOR searches the address recorded on each transaction, not a separate "
            "current-address directory.",
            "You can combine address parts with filer IDs, dates, amounts, and "
            "transaction subtype to narrow a large result set.",
            "Full-address search is normalized; the individual address-part fields "
            "are best when you know only part of an address.",
        ],
        [
            "Finding different people or organizations reporting the same address.",
            "Looking for contributions associated with a business, residence, or "
            "mailing location.",
            "Checking whether an address appears across multiple filers or years.",
        ],
        [
            _example(
                "Find activity on one street",
                ["Street name contains: Hawthorne", "City contains: Portland"],
                "Look for repeated house numbers, related names, and transactions "
                "reported to several committees.",
            ),
            _example(
                "Review a ZIP code for larger transactions",
                ["ZIP5: 97301", "Min amount: 1000", "Start date: 2025-01-01"],
                "Sort or export the results to compare filers, counterparties, and "
                "the exact addresses entered in ORESTAR.",
            ),
        ],
        [
            "An address match is a research clue, not proof that records belong to "
            "the same person or organization.",
            "Older records may contain former addresses, spelling differences, "
            "post-office boxes, or incomplete fields.",
        ],
    ),
    "ask_database": _entry(
        "Research reported amounts, filers, donors, spending, amendments and penalty cases. "
        "Use Generate SQL or Manual SQL for other read-only searches.",
        [
            "Research answers supported questions with built-in queries. For unfamiliar wording, Ollama can suggest a topic or request clarification. Inspect the subject, date range, sources and filters above the results.",
            "Keep Continue this search checked for follow-ups. Ask ‘Which of those had penalties?’ to narrow a ranked group. Uncheck to start fresh. Examples start a new search.",
            "Export this answer saves the original bounded result, up to 500 rows. Research results expire after 30 minutes or sooner if evicted, the application restarts or data changes.",
            "Generate SQL sends the question and schema guide to Ollama. Manual SQL runs your own query. Select Validate SQL without running it to inspect a draft. A search has a 90-second budget. Cancel discards the answer, though an outstanding model request may finish.",
        ],
        [
            "Exploring a question that is not covered by a fixed query module.",
            "Building a quick aggregate, ranking, or multi-field filter.",
            "Drafting SQL that can later become a repeatable CFOR module.",
        ],
        [
            _example(
                "Rank committee-transfer recipients",
                [
                    "Question: Which committees received the most money from other "
                    "committees during 2025? Show total amount and transaction count."
                ],
                "Research totals cash contributions reported by recipients. Compare both sides with ‘What moved between PAC 1 and PAC 2 in 2025?’ using the relevant committee IDs.",
            ),
            _example(
                "Inspect one filer's larger expenses",
                [
                    "Question: Show filer 416's cash expenditures of at least $1,000 "
                    "in 2025, grouped by payee, with totals and counts."
                ],
                "The minimum applies to each payment. Check the scope and compare important rows in Transaction Search.",
            ),
        ],
        [
            "The model can misunderstand the schema or your intent. Always read the "
            "generated SQL and spot-check source transactions.",
            "This is local AI assistance, not an autonomous investigator or a legal conclusion.",
        ],
    ),
    "penalty_notices": _entry(
        "Search Oregon campaign-finance penalty notices that have reached a final "
        "order, using filer, violation, status, date, year, and amount filters.",
        [
            "The module searches the separately imported Oregon Open Data penalty table.",
            "Each case appears once under its reported name. Searches also match other "
            "recorded names for the same filer ID. Transaction counts and dates cover all those names.",
            "Final-order dates describe the enforcement record; they are not the "
            "dates of the underlying campaign-finance transactions.",
            "Status and penalty amount should always be read together with the violation text.",
        ],
        [
            "Finding a committee's recent enforcement history.",
            "Reviewing recurring late or insufficient filing notices.",
            "Identifying larger assessed penalties or cases referred to collections.",
        ],
        [
            _example(
                "Check one committee",
                ["Filer ID(s): enter a known filer ID", "Final order from: 2023-01-01"],
                "Compare case numbers, violation periods, final-order dates, status, "
                "and penalty amounts rather than counting every row as a violation.",
            ),
            _example(
                "Find higher-value unresolved-looking cases",
                ["Minimum penalty: 500", "Case status: Referred to Collections"],
                "Use the result as enforcement context and open the source record if "
                "you need the complete order or procedural history.",
            ),
        ],
        [
            "A notice may be waived, paid, closed with no violation, or otherwise "
            "resolved; the presence of a row alone is not a current adverse finding.",
            "The imported public dataset begins in 2023 and does not represent all "
            "historical Oregon campaign-finance enforcement.",
        ],
    ),
    "amended_transaction_chains": _entry(
        "Show every exported version of a transaction when two or more rows share "
        "the same ORESTAR ORIGINAL_ID.",
        [
            "ORESTAR amendments usually retain an original identifier while assigning "
            "a later transaction identifier to the changed version.",
            "CFOR returns the chain together so amounts, dates, names, addresses, "
            "purposes, and filing details can be compared.",
            "The module defaults to full source history. Transaction filters identify "
            "matching chains without hiding their other versions; the record-scope "
            "selector can deliberately narrow which versions are displayed.",
        ],
        [
            "Understanding why a transaction changed or disappeared from a current-only view.",
            "Finding material amount, counterparty, date, or purpose changes.",
            "Checking the filing chronology around an amended report.",
        ],
        [
            _example(
                "Inspect a known transaction family",
                ["Original ID(s): paste an ORIGINAL_ID from another query", "Max rows: 100"],
                "Compare transaction status and ID, amount, contributor/payee, purpose, "
                "filed date, and due date across the returned rows.",
            ),
            _example(
                "Find a filer's amendments involving one entity",
                [
                    "Filer ID(s): enter the committee ID",
                    "Contributor/payee contains: enter part of the entity name",
                    "Start date and End date: choose the period under review",
                ],
                "Look for chains with meaningful changes, then verify the source filing "
                "before drawing conclusions about why it was amended.",
            ),
        ],
        [
            "An amendment is normal reporting activity and is not inherently suspicious.",
            "The public export may not explain the reason for a change or preserve "
            "every intermediate interface event.",
        ],
    ),
    "committee_activity_patterns": _entry(
        "Apply explainable detectors to committee-to-committee transfers for rapid "
        "outbound dispersal, repeated amounts, and large year-over-year changes.",
        [
            "Choose one committee and one detector, then set the amount, time-window, "
            "counterparty, or annual-change thresholds.",
            "The detectors use grouped cash reports. Different-date pairs and two-to-one combinations remain tentative. Overlapping windows can be expanded individually.",
            "Annual changes use comparable calendar dates. CFOR prefers prior years of the same parity, then looks for recent active years. Check the comparison years for gaps.",
            "Each finding reports the transactions and measurable features that caused it to rank.",
        ],
        [
            "Finding a committee that rapidly distributed money to several committees.",
            "Spotting a burst of identical or near-identical transfer amounts.",
            "Comparing a committee's transfer activity from one year to the next.",
        ],
        [
            _example(
                "Look for hub-and-spoke dispersal",
                [
                    "Committee ID: enter the source committee",
                    "Pattern: Rapid outbound hub/spoke",
                    "Minimum transfer: 500",
                    "Burst window days: 14",
                    "Minimum counterparties: 3",
                ],
                "Review whether transfers cluster around an election, fundraiser, "
                "shared purpose, or ordinary party-support activity.",
            ),
            _example(
                "Find repeated-amount bursts",
                [
                    "Committee ID: enter a committee with transfer activity",
                    "Pattern: Repeated amount burst",
                    "Minimum transfer: 250",
                    "Burst window days: 30",
                ],
                "Open the transaction IDs and compare recipients, dates, descriptions, "
                "and reporting personnel.",
            ),
        ],
        [
            "Thresholds control what is surfaced; try a broad pass, then tighten them.",
            "Timing and repeated amounts can reflect routine political strategy and do "
            "not establish coordination or wrongdoing.",
        ],
    ),
    "committee_transfers": _entry(
        "Find transactions that identify another political committee, either through "
        "a committee ID or an ORESTAR committee-style book classification.",
        [
            "Filer IDs identify the reporting committee; other committee IDs identify "
            "the counterparty.",
            "Direction distinguishes money received from money sent by the filer.",
            "Name, date, subtype, and amount filters can be combined for targeted review.",
        ],
        [
            "Building a clean list of transfers between selected committees.",
            "Finding the source or recipient committees around an interesting transaction.",
            "Discovering committee IDs to use in the pattern modules.",
        ],
        [
            _example(
                "Map both directions for one filer",
                ["Filer ID(s): 416", "Direction: All", "Start date: 2025-01-01"],
                "Compare money-in and money-out rows and note counterparty committee IDs "
                "for follow-up in Investigation Patterns.",
            ),
            _example(
                "Check transfers between known committees",
                [
                    "Filer ID(s): enter one or more reporting committees",
                    "Contributor/Payee Committee ID(s): enter the other committee IDs",
                    "Min amount: 1000",
                ],
                "Confirm whether both committees reported the transfer and whether CFOR "
                "marks the records as corroborating sides of one movement.",
            ),
        ],
        [
            "Two ORESTAR rows can describe the two reporting sides of one transfer; do "
            "not add them together without checking the transaction roles.",
            "Committee classification and counterparty IDs are not populated on every record.",
        ],
    ),
    "contributor_payee_search": _entry(
        "Search contributor and payee names with exact, contains, starts-with, "
        "ends-with, or loose-person-name matching and optional transaction filters.",
        [
            "Enter one or more names and choose the matching method appropriate to how "
            "certain you are about the spelling.",
            "Loose person matching normalizes punctuation, suffixes, and some middle initials.",
            "Filer, direction, date, subtype, amount, employer, occupation, and location "
            "filters reduce false matches.",
        ],
        [
            "Following one donor or vendor across multiple committees.",
            "Finding spelling or formatting variations of a person's name.",
            "Reviewing contributions connected to an employer, occupation, city, or state.",
        ],
        [
            _example(
                "Trace a person across committees",
                [
                    "Contributor / Payee name(s): enter the person's name",
                    "Search type: Loose person match",
                    "Direction: Money in",
                ],
                "Compare addresses, employers, occupations, and dates before deciding "
                "whether similarly named records represent the same person.",
            ),
            _example(
                "Review payments to a vendor",
                [
                    "Contributor / Payee name(s): enter a distinctive part of the vendor name",
                    "Search type: Contains",
                    "Direction: Money out",
                    "Min amount: 500",
                ],
                "Group the export by filer or use Entity Summary to see which committees "
                "reported the same vendor.",
            ),
        ],
        [
            "Names are committee-entered data. A match alone does not prove identity.",
            "Begin with a looser search when spelling is uncertain, then add address, "
            "employer, or filer filters to confirm likely matches.",
        ],
    ),
    "coordination_patterns": _entry(
        "Apply timing-and-amount detectors to transfers involving a selected committee: "
        "synchronized transfers, converging funding, and rapid pass-through or dispersal.",
        [
            "CFOR compares cash reports in the selected time window. Check the number of distinct committees separately from the number of payments. Expand overlapping candidates to inspect alternative explanations.",
            "Participant and amount thresholds define how much corroborating structure a "
            "pattern needs before it is shown.",
            "Pass-through coverage compares outgoing amounts with recent incoming amounts; "
            "it does not trace specific dollars.",
        ],
        [
            "Finding several committees sending equal amounts on or near the same date.",
            "Finding money from several sources converging on one committee.",
            "Finding a committee receiving funds and soon distributing a similar total.",
        ],
        [
            _example(
                "Find synchronized equal-amount activity",
                [
                    "Committee ID: enter the committee under review",
                    "Pattern: Synchronized equal-amount transfers",
                    "Window days: 7",
                    "Minimum source/target committees: 3",
                ],
                "Review transaction descriptions, election timing, shared vendors, and "
                "ordinary party or caucus programs that could explain the pattern.",
            ),
            _example(
                "Screen for rapid pass-through",
                [
                    "Committee ID: enter an intermediary candidate or PAC",
                    "Pattern: Rapid pass-through/dispersal",
                    "Window days: 30",
                    "Minimum pass-through coverage: 70",
                    "Maximum pass-through coverage: 130",
                ],
                "Inspect the complete money-in and money-out timeline. Similar totals do "
                "not establish that incoming funds financed particular outgoing transfers.",
            ),
        ],
        [
            "These detectors identify correlations, not agreements, control, earmarking, "
            "or legal coordination.",
            "Use broader windows for discovery and narrower windows for focused follow-up.",
        ],
    ),
    "entity_summary": _entry(
        "Group normalized contributor or payee records to summarize transaction counts, "
        "amounts, filers, and recurring address or employment attributes.",
        [
            "CFOR groups normalized names and supporting entity fields from the helper table.",
            "Minimum count and total filters surface entities with repeated or higher-value activity.",
            "Address, employer, occupation, and book-type filters can focus the grouping.",
        ],
        [
            "Finding entities that appear repeatedly across multiple committees.",
            "Exploring clusters tied to an employer, occupation, street, or ZIP code.",
            "Getting an aggregate starting point before opening transaction-level records.",
        ],
        [
            _example(
                "Find recurring entities at one address",
                [
                    "Street name contains: enter the street",
                    "City contains: enter the city",
                    "Min transaction count: 2",
                ],
                "Compare normalized entity names, exact addresses, filer counts, and totals; "
                "then open the underlying transactions.",
            ),
            _example(
                "Explore an employer cluster",
                ["Employer contains: enter an employer name", "Min total amount: 1000"],
                "Look for distinct individuals, common addresses, and which committees "
                "received or made the associated transactions.",
            ),
        ],
        [
            "Normalization reduces superficial differences but cannot reliably resolve identity.",
            "Households, shared offices, registered agents, and mail services can create "
            "legitimate clusters.",
        ],
    ),
    "filer_lookup": _entry(
        "Find the ORESTAR filer ID associated with a committee or filer name.",
        [
            "Searches the filer helper table by exact, contains, starts-with, or ends-with matching.",
            "Results provide the filer ID needed by most other CFOR modules.",
            "A broad contains search is usually the best starting point when the formal name is unknown.",
        ],
        [
            "Finding a committee ID before starting an investigation.",
            "Checking alternate or similarly named filers.",
            "Confirming the exact name used in the transaction export.",
        ],
        [
            _example(
                "Find a committee by partial name",
                ["Filer name: House Builders", "Search type: Contains"],
                "Copy the matching filer ID into Committee Transfers, Money Flow Summary, "
                "or an investigation-pattern module.",
            ),
            _example(
                "Check a known exact name",
                ["Filer name: enter the full committee name", "Search type: Exact match"],
                "If no row appears, retry with Contains to account for punctuation, abbreviations, "
                "or a longer registered name.",
            ),
        ],
        [
            "Similar names can belong to different committees; carry the numeric filer ID forward.",
            "The displayed name reflects names present in the imported transaction data and "
            "may not represent a committee's current legal name.",
        ],
    ),
    "filer_money_flow_summary": _entry(
        "Summarize a filer's incoming or outgoing money by contributor or payee over a "
        "selected period.",
        [
            "Enter one or more filer IDs and choose money in or money out.",
            "CFOR groups matching transactions by counterparty and reports counts and totals.",
            "Date and minimum-amount filters let you focus on a campaign period or larger records.",
        ],
        [
            "Identifying a committee's largest donors, payees, or transfer counterparties.",
            "Comparing the concentration of money among a few entities.",
            "Finding counterparties worth opening in transaction-level searches.",
        ],
        [
            _example(
                "Find a filer's largest sources",
                ["Filer ID(s): 416", "Direction: Money in", "Start date: 2025-01-01"],
                "Review the largest totals and transaction counts, then search the source "
                "name to see activity with other filers.",
            ),
            _example(
                "Review larger outgoing payments",
                [
                    "Filer ID(s): enter the committee ID",
                    "Direction: Money out",
                    "Min amount: 1000",
                ],
                "Compare large vendors and committee recipients, while remembering that the "
                "minimum applies to individual rows before grouping.",
            ),
        ],
        [
            "Name variations may split one real-world entity into several groups.",
            "Totals should be checked against source transactions when amendments, refunds, "
            "or mirrored committee reports may matter.",
        ],
    ),
    "filer_summary": _entry(
        "Return a compact all-time transaction summary for matching filers, including "
        "transaction counts and total money in and out.",
        [
            "Search by filer ID, partial filer name, or both.",
            "The helper table aggregates the imported transaction database for fast orientation.",
            "Minimum transaction count can remove very small or incidental filers from a name search.",
        ],
        [
            "Confirming that you selected the intended filer.",
            "Comparing the rough scale of similarly named committees.",
            "Choosing which filers warrant a more detailed year or money-flow review.",
        ],
        [
            _example(
                "Orient around one filer",
                ["Filer ID(s): 416"],
                "Use the name and broad totals as context, then move to Filer Year Summary "
                "or Money Flow Summary for period-specific analysis.",
            ),
            _example(
                "Compare similarly named committees",
                ["Filer name contains: Education", "Min transaction count: 25"],
                "Distinguish committees by filer ID and scale rather than assuming similar "
                "names refer to the same organization.",
            ),
        ],
        [
            "These are broad imported-data totals and are not a statement of current cash on hand.",
            "Amended or replaced rows can affect simple historical totals; use transaction-level "
            "modules when exact accounting matters.",
        ],
    ),
    "filer_year_summary": _entry(
        "Show one row per filer and transaction year, with amounts broken out by major "
        "transaction subtypes.",
        [
            "Search by filer ID or name and optionally limit the year range.",
            "The module groups transactions by calendar year and uses the latest filer name seen that year.",
            "Subtype totals provide a quick picture of contributions, expenditures, loans, "
            "refunds, and other reported activity.",
        ],
        [
            "Seeing how a committee's activity changed across election cycles.",
            "Spotting years with unusual inflows, expenses, loans, or adjustments.",
            "Choosing date ranges for deeper transaction or pattern searches.",
        ],
        [
            _example(
                "Compare recent years for one filer",
                ["Filer ID(s): 416", "Min year: 2022", "Max year: 2026"],
                "Look for sharp changes in total contributions, expenditures, and committee "
                "transfers, then investigate the underlying year.",
            ),
            _example(
                "Survey filers sharing a name term",
                ["Filer name contains: Senate", "Min year: 2024", "Max year: 2026"],
                "Keep filer IDs separate and compare annual scale before selecting committees "
                "for a more focused review.",
            ),
        ],
        [
            "Calendar-year summaries do not equal election-cycle totals or current balances.",
            "A later name in one year can differ from the name displayed for the same filer in another year.",
        ],
    ),
    "investigation_patterns": _entry(
        "Look for return flows, two-step paths, recurring paths and three-committee cycles involving a selected committee.",
        [
            "CFOR groups compatible cash reports within seven days. A possible pair or combined report counts once for screening. Its date is the earliest report date. Inspect all source reports to verify the interpretation.",
            "Review queues distinguish money-flow leads, possible reporting explanations and insufficient information. Check the ranking reason and next check separately from evidence quality.",
            "Recurring paths require separate periods with similar, distinctive amounts. Payments on the same day have unknown order. Expand overlapping candidates or show them individually for separate review and export.",
            "Elapsed-day and amount-similarity settings control how closely path segments must align.",
            "B’s own reported dates carry extra weight for closely matching two-step amounts within 14 days. Rapid Transfer Review shows the surrounding receipts and expenses.",
            "A possible refund or lost or returned check within 180 days lowers priority. Matching uses the same filer, counterparty and cents. Verify the listed references separately. No amounts are subtracted.",
            "For a two-step path, look for direct A-to-C contributions within 30 days either side of B’s payment or the second group date if missing. Matching candidate or controlling candidate names on the payment day can indicate an affiliation. Verify identity.",
            "Findings preserve the committee and transaction IDs for source-record review and case saving.",
        ],
        [
            "Finding money sent to a committee that later sends money back.",
            "Finding A-to-B-to-C transfer paths within a short period.",
            "Finding closed A-to-B-to-C-to-A transfer cycles.",
        ],
        [
            _example(
                "Screen for return flows",
                [
                    "Committee ID: enter the candidate or PAC of interest",
                    "Pattern: Return flow",
                    "Minimum amount per edge: 500",
                    "Maximum elapsed days: 90",
                    "Minimum amount similarity: 70",
                ],
                "Review every path transaction and consider normal reciprocal support, refunds, "
                "shared events, or election-cycle timing.",
            ),
            _example(
                "Find short multi-committee paths",
                [
                    "Committee ID: enter the starting or ending committee",
                    "Pattern: Two-step path",
                    "Maximum elapsed days: 30",
                    "Minimum amount similarity: 60",
                ],
                "Use Committee Transfers to inspect surrounding activity and determine whether "
                "the apparent path is isolated or part of a broader program.",
            ),
        ],
        [
            "Similar timing and amounts do not trace particular dollars or prove an agreement.",
            "A result can reflect routine transfers, party support, refunds, or independent decisions.",
        ],
    ),
    "oregon_law_review": _entry(
        "Apply a versioned set of cited Oregon reporting and disclosure checks that can "
        "be evaluated conservatively from the current public export.",
        [
            "Select one or more filer IDs and either one rule or all currently actionable rules.",
            "Each result states the evidence, fields to review, rule version, official citation, "
            "and facts the export cannot establish.",
            "Rules that require underlying change dates, election classifications, deposit "
            "dates, or future-effective law remain visible but disabled.",
        ],
        [
            "Screening recorded filing dates against ORESTAR's recorded due dates.",
            "Finding missing contributor, payee, purpose, description, or loan fields.",
            "Checking whether a committee-sourced in-kind entry has an exact public cross-report match.",
        ],
        [
            _example(
                "Review contributor disclosure fields",
                [
                    "Filer ID(s): 416",
                    "Oregon-law rule: Contributor detail after calendar-year aggregate exceeds $100",
                    "Maximum results: 25",
                ],
                "Distinguish potential identity/address issues from occupation or employer gaps "
                "classified as needing additional facts.",
            ),
            _example(
                "Screen recorded filing timing",
                [
                    "Filer ID(s): enter the committee under review",
                    "Oregon-law rule: Recorded filing after ORESTAR due date",
                    "Minimum hours after recorded due date: 1",
                ],
                "Check transaction status carefully. An amendment date may not reveal when the "
                "original transaction was first filed.",
            ),
        ],
        [
            "Results are research triage states, never determinations that Oregon law was violated.",
            "Use the linked official sources and obtain filing history or committee records before "
            "reaching a legal conclusion.",
            "The current ruleset applies only to the supported dates shown in the module.",
        ],
    ),
    "reporting_review": _entry(
        "Apply versioned observational checks to filing delays, filing clusters, transaction "
        "version changes, and selected penalty statuses without asserting legal violations.",
        [
            "Select one or more filer IDs and an observation type or all observations.",
            "Default delay and cluster checks compare the recorded dates on original reports. Select the individual timing rule to also inspect amendments with an unverified original.",
            "Material version changes compare the original and current amendment. Revised committee ID or purpose code compares the current amendment with the complete predecessor linked in its source history. Other changes may exist in the full chain.",
            "Thresholds control delay length, cluster size, and amendment amount changes.",
            "Rows carry a stable finding ID and can be saved to an investigation for review.",
        ],
        [
            "Finding records filed after the due date stored in the export.",
            "Finding many transactions filed together after their recorded due dates.",
            "Finding larger changes between transaction versions or relevant penalty context.",
        ],
        [
            _example(
                "Look for bulk late-filing clusters",
                [
                    "Filer ID(s): enter the committee ID",
                    "Observation rule: Bulk late-filing cluster",
                    "Minimum days after due date: 7",
                    "Minimum transactions in filing cluster: 5",
                ],
                "Compare transaction dates, due dates, and the common filing date; then check "
                "whether amendments or special circumstances explain the cluster.",
            ),
            _example(
                "Find material version changes",
                [
                    "Filer ID(s): enter the committee ID",
                    "Observation rule: Material transaction version change",
                    "Minimum amendment amount change: 1000",
                ],
                "Inspect the full amendment chain for changed parties, purposes, dates, and amounts.",
            ),
        ],
        [
            "This module reports data observations, not Oregon-law conclusions; use Oregon Law "
            "Review when you need a cited legal-screening rule.",
            "Penalty notices are contextual records and do not increase a pattern's interest score.",
        ],
    ),
    "saved_findings": _entry(
        "Find detector and Oregon-law leads that have been saved for human review, organized "
        "by investigation, review label, and evidence identifiers.",
        [
            "Saving a finding preserves its stable ID, module, explanation, committee IDs, "
            "transaction IDs, dates, label, and notes in the local review database.",
            "Search by investigation name, review label, or a committee/transaction identifier.",
            "Open the linked investigation to edit findings, inspect evidence, and export a report.",
        ],
        [
            "Returning to leads marked for follow-up.",
            "Finding every saved lead involving a committee or transaction.",
            "Separating interesting, explained, false-positive, and unreviewed results.",
        ],
        [
            _example(
                "Open all follow-up work",
                ["Review label: Follow up", "Maximum rows: 500"],
                "Open each investigation, record what was checked, and update the label when the "
                "lead is explained or needs more work.",
            ),
            _example(
                "Find a known evidence item",
                ["Committee or transaction ID contains: paste an ID from a source record"],
                "Use the saved explanation and notes to recover why the item was retained and "
                "which other records belong to the same case.",
            ),
        ],
        [
            "Saved findings are local to the configured CFOR review database and are not synced to GitHub.",
            "A saved or high-interest result is still a research lead until a person reviews the evidence.",
        ],
    ),
    "transactions_search": _entry(
        "Perform the broadest transaction-level search in CFOR by combining committee, "
        "counterparty, date, subtype, direction, amount, location, employment, address, "
        "purpose, and record-status filters.",
        [
            "Blank fields are ignored, so begin with the facts you know and add filters gradually.",
            "Filer fields describe the reporting committee; contributor/payee fields describe "
            "the other party recorded on the transaction.",
            "Special switches can focus on committee transactions, miscellaneous entries, "
            "out-of-state parties, or changed/replaced transaction rows.",
        ],
        [
            "Verifying the source rows behind a summary or detector finding.",
            "Building a targeted dataset for one committee, entity, period, or purpose.",
            "Finding unusual amounts, locations, descriptions, or amendment statuses.",
        ],
        [
            _example(
                "Review one filer's larger 2025 expenses",
                [
                    "Filer ID(s): 416",
                    "Start date: 2025-01-01",
                    "End date: 2025-12-31",
                    "Direction: Money out",
                    "Min amount: 1000",
                ],
                "Compare payees, purposes, addresses, filing dates, and whether any rows were amended.",
            ),
            _example(
                "Find out-of-state contributions tied to an employer",
                [
                    "Direction: Money in",
                    "Out of state?: Yes",
                    "Employer contains: enter part of the employer name",
                    "Min amount: 100",
                ],
                "Check contributor identity and addresses carefully; similar employer names and "
                "committee-entered abbreviations can split or combine apparent groups.",
            ),
        ],
        [
            "The default preview is limited; export the full result when you need complete analysis.",
            "ORESTAR rows can include amendments, reversals, miscellaneous buckets, and two sides "
            "of committee transfers. Read subtype and transaction status before totaling rows.",
        ],
    ),
}


def get_module_help(key: str, meta: dict) -> dict:
    """Return tailored help or a useful fallback for a newly added module."""
    if key in MODULE_HELP:
        return MODULE_HELP[key]
    name = meta.get("name", key.replace("_", " ").title())
    description = meta.get("description", "Run this query against the local CFOR database.")
    return _entry(
        description,
        [
            f"Choose filters for {name}, run a preview, and inspect the returned source fields.",
            "Use Export CSV when the preview limit is smaller than the result you need.",
        ],
        ["Exploring the records described by this module."],
        [
            _example(
                "Start broad, then narrow",
                ["Enter the one identifier or date range you know", "Keep the first preview small"],
                "Use values found in the preview to add more precise filters.",
            ),
            _example(
                "Export a verified result",
                ["Run the preview first", "Select Export CSV after confirming the filters"],
                "Keep the filters with your notes so the result can be reproduced.",
            ),
        ],
        ["Results are research aids and should be checked against source records."],
    )


def validate_module_help(keys) -> None:
    """Raise when a current module lacks sufficiently useful tailored guidance."""
    missing = sorted(set(keys) - set(MODULE_HELP))
    if missing:
        raise ValueError("Missing tailored help for module(s): " + ", ".join(missing))
    for key in keys:
        entry = MODULE_HELP[key]
        for field in ("summary", "how_it_works", "useful_for", "examples", "tips"):
            if not entry.get(field):
                raise ValueError(f"Module help {key!r} is missing {field}.")
        if len(entry["examples"]) < 2:
            raise ValueError(f"Module help {key!r} needs at least two examples.")
        for example in entry["examples"]:
            if not all(example.get(field) for field in ("title", "settings", "look_for")):
                raise ValueError(f"Module help {key!r} contains an incomplete example.")
