"""B9: specification of the questions added in qrels v3 (the 38 v2 questions are carried over unchanged).

Each question was written from the documents (page excerpts read from the original PDFs and knowledge of
what each document covers) BEFORE any search was run. `pattern` is a case-insensitive regex for the answer
evidence; benchmarks/realworld_qrels_build.py scans every page in `scope` of the original PDFs and marks
every matching page relevant, then renders each match from the page image for visual verification.
`visual` lists pages confirmed only by looking at the rendered page (garbled scan text). For scanned
documents whose first pages also exist as image-only extracts, the extract's page counts too (`derived`).
kind: factual | semantic (paraphrased, little word overlap) | natural (conversational) | multidoc (similar
information in several documents) | unanswerable (no page answers it; scope = whole corpus).
"""

R, T, TB, M, P, S = "research", "technical", "tables", "mixed", "plaintext", "scanned"
ATT, BERT, RAG = "research/arxiv_1706.03762_attention.pdf", "research/arxiv_1810.04805_bert.pdf", "research/arxiv_2005.11401_rag.pdf"
SB, CB, HN = "research/arxiv_1908.10084_sbert.pdf", "research/arxiv_2004.12832_colbert.pdf", "research/arxiv_1603.09320_hnsw.pdf"
CP, SV = "research/arxiv_2309.07597_cpack_bge.pdf", "research/arxiv_2312.10997_rag_survey.pdf"
N53, N63, RMF, CSF = ("technical/nist_sp800-53r5.pdf", "technical/nist_sp800-63b.pdf",
                      "technical/nist_ai100-1_ai_rmf.pdf", "technical/nist_cswp29_csf2.pdf")
SE, TPG = "technical/nasa_systems_engineering_handbook_2016.pdf", "technical/nasa_thermally_perfect_flow_2004.pdf"
AES, SHA, W4, P15 = "tables/nist_fips197_aes.pdf", "tables/nist_fips180-4_sha.pdf", "tables/irs_fw4.pdf", "tables/irs_p15t.pdf"
CON, CHIPS, ERP = "mixed/us_constitution_gpo.pdf", "mixed/plaw_117_167_chips_act.pdf", "mixed/erp_2024_economic_report.pdf"
RFC = "plaintext/rfc9110_http_semantics.pdf"
TR, TN92, TN16, TN72 = ("scanned/naca_tr1135_compressible_flow.pdf", "scanned/naca_compressible_flow_tables_air.pdf",
                        "scanned/naca_hypergeometric_tables.pdf", "scanned/naca_2d_compressible_flows.pdf")
DERIVED = {TR: ("scanned_imageonly/naca_tr1135_p1-12_imageonly.pdf", 12),
           TN92: ("scanned_imageonly/naca_flow_tables_air_p1-6_imageonly.pdf", 6)}

Q = [
    # ---- research papers
    ("n001", R, "factual", "What dropout rate is used for the base Transformer model?", [ATT], r"P ?drop ?= ?0\.1"),
    ("n002", R, "factual", "What label smoothing value was used when training the Transformer?", [ATT], r"label smoothing of value"),
    ("n003", R, "semantic", "Why does the Transformer divide attention scores by the square root of the key dimension?", [ATT], r"scale the dot products by"),
    ("n004", R, "factual", "Which optimizer was used to train the Transformer?", [ATT], r"We used the Adam optimizer"),
    ("n005", R, "factual", "How long did it take to train the big Transformer models?", [ATT], r"3\.5 days"),
    ("n006", R, "factual", "What fraction of input tokens does BERT mask during pre-training?", [BERT], r"15% of all WordPiece tokens|15% of the token positions"),
    ("n007", R, "factual", "How many parameters does BERT-large have?", [BERT], r"340M"),
    ("n008", R, "factual", "Which text corpora were used to pre-train BERT?", [BERT], r"BooksCorpus"),
    ("n009", R, "natural", "Does BERT get worse on QNLI and MNLI if you drop the next sentence prediction objective?", [BERT], r"removing NSP hurts performance significantly"),
    ("n010", R, "factual", "Which pre-trained seq2seq model is the RAG generator?", [RAG], r"BART-large"),
    ("n011", R, "factual", "How many training examples are in the SearchQA-based split used for Jeopardy question generation in RAG?", [RAG], r"100K train, 14K dev,? and 27K test"),
    ("n012", R, "semantic", "How does RAG judge whether a generated statement is factual in its human evaluation?", [RAG], r"factuality as whether a statement can be corroborated"),
    ("n013", R, "factual", "Which pooling strategy is the default in Sentence-BERT?", [SB], r"default configuration is MEAN"),
    ("n014", R, "factual", "How long does it take to fine-tune SBERT?", [SB], r"less than 20 minutes"),
    ("n015", R, "factual", "How many training triplets were used for the Wikipedia section distinction task in SBERT?", [SB], r"1\.8 Million training triplets"),
    ("n016", R, "semantic", "How does ColBERT encode queries and documents before comparing them?", [CB], r"Under late interaction"),
    ("n017", R, "factual", "How many times more FLOPs does BERT need than ColBERT when re-ranking 1000 documents?", [CB], r"13,900"),
    ("n018", R, "factual", "How many documents per batch does ColBERT feed through its encoder during indexing?", [CB], r"b ?= ?128"),
    ("n019", R, "factual", "Which library served as the product quantization baseline in the HNSW experiments?", [HN], r"Faiss"),
    ("n020", R, "factual", "On which CPU were the 5M SIFT parameter experiments in the HNSW paper run?", [HN], r"Intel Core i5 2400"),
    ("n021", R, "semantic", "How does hierarchical NSW organise graph links into layers?", [HN], r"separate the links according to their length scale"),
    ("n022", R, "factual", "How many public datasets does the C-MTEB benchmark collect?", [CP], r"35 public datasets"),
    ("n023", R, "factual", "What groups of evaluation tasks does C-MTEB cover?", [CP], r"6 groups of evaluation tasks"),
    ("n024", R, "factual", "What is the checkpoint produced by fine-tuning on unlabeled C-MTP called?", [CP], r"denoted as BGE-pretrain"),
    ("n025", R, "semantic", "In basic RAG, how are document chunks chosen for a user query?", [SV], r"retrieves the top K chunks"),
    ("n026", R, "factual", "Which small language models does LLMLingua use to remove unimportant tokens?", [SV], r"GPT-2 Small or LLaMA-7B"),
    ("n027", R, "factual", "What does CRAG train to assess the quality of retrieved documents?", [SV], r"lightweight retrieval evaluator"),
    # ---- technical / long standards
    ("n028", T, "factual", "What is control SI-3 in NIST SP 800-53?", [N53], r"SI-3 MALICIOUS CODE PROTECTION"),
    ("n029", T, "factual", "What does SP 800-53 control PM-30 address?", [N53], r"PM-30 SUPPLY CHAIN RISK MANAGEMENT STRATEGY"),
    ("n030", T, "factual", "How does SP 800-53 define an insider threat?", [N53], r"insider threat \[CNSSI 4009"),
    ("n031", T, "factual", "Which SP 800-53 control covers remote access?", [N53], r"AC-17 REMOTE ACCESS"),
    ("n032", T, "semantic", "Who looks at risk from an organization-wide perspective according to SP 800-53?", [N53], r"Establish a Risk Executive \(function\)"),
    ("n033", T, "factual", "What is SP 800-53 control IR-4?", [N53], r"IR-4 INCIDENT HANDLING"),
    ("n034", T, "factual", "Which SP 800-53 control requires system backups?", [N53], r"CP-9 SYSTEM BACKUP"),
    ("n035", T, "factual", "Which SP 800-53 control protects information at rest?", [N53], r"SC-28 PROTECTION OF INFORMATION AT REST"),
    ("n036", T, "natural", "Why would an organization deliberately disrupt its own systems?", [N53], r"best method of assessing system resilience is to disrupt"),
    ("n037", T, "factual", "How long must a memorized secret chosen randomly by the verifier be?", [N63], r"at least 6 characters in length"),
    ("n038", T, "natural", "Should a website force users to mix uppercase letters, digits and symbols in passwords?", [N63], r"SHOULD NOT impose other composition rules"),
    ("n039", T, "natural", "Do I have to change my password every 90 days under NIST guidance?", [N63], r"SHOULD NOT require memorized secrets to be changed arbitrarily"),
    ("n040", T, "factual", "Why are OTP authenticators with manual entry not verifier impersonation-resistant?", [N63], r"SHALL NOT be considered verifier impersonation-resistant"),
    ("n041", T, "factual", "How must the verifier and the CSP communicate when they are separate entities?", [N63], r"mutually-authenticated secure channel"),
    ("n042", T, "semantic", "How can the risk of a stolen authenticator be reduced?", [N63], r"multi-factor authenticators that need to be activated"),
    ("n043", T, "factual", "How does the NIST AI RMF define an AI system?", [RMF], r"engineered or machine-based system that can"),
    ("n044", T, "factual", "What does MEASURE 1.3 of the AI RMF require?", [RMF], r"MEASURE 1\.3: Internal experts"),
    ("n045", T, "factual", "Who are third-party entities in the AI RMF?", [RMF], r"Third-party entities are responsible for AI design"),
    ("n046", T, "factual", "What are the characteristics of trustworthy AI in the AI RMF?", [RMF], r"valid and reliable, safe, secure and resilient"),
    ("n047", T, "factual", "What are the six functions of the NIST Cybersecurity Framework 2.0?", [CSF], r"GOVERN, IDENTIFY, PROTECT, DETECT, RESPOND,? and RECOVER"),
    ("n048", T, "factual", "What does CSF subcategory GV.PO-01 require?", [CSF], r"GV\.PO-01"),
    ("n049", T, "factual", "What does CSF subcategory RC.RP-06 describe?", [CSF], r"RC\.RP-06"),
    ("n050", T, "factual", "What is a Partial tier in the Cybersecurity Framework tiers?", [CSF], r"Tier 1: Partial|Partial \(Tier 1\)"),
    ("n051", T, "factual", "How many times does the systems engineering engine cycle from Pre-Phase A through Phase D?", [SE], r"cycles five times"),
    ("n052", T, "factual", "How should a product requirement be worded according to the NASA Systems Engineering Handbook?", [SE], r"The product shall"),
    ("n053", T, "factual", "How often should the status of each technical risk be monitored?", [SE], r"Monitor the Status of Each Technical Risk Periodically"),
    ("n054", T, "factual", "Which NASA procedural requirement covers software engineering?", [SE], r"NPR 7150\.2"),
    ("n055", T, "factual", "What revision information should be updated in the NASA HSI Plan?", [SE], r"Update the HSI Plan revision history"),
    ("n056", T, "factual", "What can the TPG code compute for gas mixtures?", [TPG], r"TPG code can be used to compute the thermally perf"),
    ("n057", T, "factual", "Which polynomial fit is used for the cp/R temperature data in the TPG code?", [TPG], r"\(A1-A7\) fourth-order polynomial"),
    ("n058", T, "factual", "How does the TPG code handle reaching the end of the gas data file?", [TPG], r"End-of-?File"),
    # ---- tables and forms
    ("n059", TB, "factual", "What is the state in the AES algorithm?", [AES], r"array of bytes called the state"),
    ("n060", TB, "factual", "Which fixed word defines the AES MixColumns matrix?", [AES], r"\{02\},\{01\},\{01\},\{03\}"),
    ("n061", TB, "factual", "Which 256-bit key is used in the AES key expansion example?", [AES], r"60 3d eb 10 15 ca 71 be"),
    ("n062", TB, "factual", "Which AES transformation is its own inverse?", [AES], r"is its own inverse"),
    ("n063", TB, "factual", "What is the maximum message length for SHA-256?", [SHA], r"less than 264 bits"),
    ("n064", TB, "factual", "How is a message padded before SHA-256 hashing?", [SHA], r"Append the bit .1. to the end of the message"),
    ("n065", TB, "factual", "Which alternative SHA-1 computation saves memory?", [SHA], r"circular queue"),
    ("n066", TB, "factual", "When may a truncated message digest be used?", [SHA], r"truncated message digest"),
    ("n067", TB, "factual", "How is the right-shift operation SHR defined in FIPS 180-4?", [SHA], r"SHR ?n ?\(x\) ?= ?x ?>> ?n"),
    ("n068", TB, "factual", "Where can employees estimate their federal income tax withholding?", [W4], r"www\.irs\.gov/W4App"),
    ("n069", TB, "factual", "Above what share of income can medical expenses be deducted on the W-4 deductions worksheet?", [W4], r"7\.5% \(0\.075\)"),
    ("n070", TB, "natural", "I started my job in the middle of the year - should I use the IRS withholding estimator?", [W4], r"Are submitting this form after the beginning of the year|are completing this form after the beginning of the year"),
    ("n071", TB, "factual", "Which worksheet is used for pensions or annuities with a 2021 or earlier Form W-4P?", [P15], r"use Worksheet 5"),
    ("n072", TB, "factual", "What amount is entered for a single payee when converting a 2021 or earlier Form W-4P?", [P15], r"Enter \$8,600 if the payee"),
    ("n073", TB, "factual", "How much is each allowance worth when converting an old Form W-4P to the new one?", [P15], r"W-4P by \$4,300"),
    # ---- mixed layout
    ("n074", M, "factual", "Where must bills for raising revenue originate?", [CON], r"Bills for raising Revenue shall originate in the House"),
    ("n075", M, "semantic", "What does it take for Congress to override a presidential veto?", [CON], r"two thirds of that House shall agree to pass the Bill"),
    ("n076", M, "factual", "When was ratification of the Eighteenth Amendment completed?", [CON], r"Ratification was completed on January 16, 1919"),
    ("n077", M, "factual", "Which amendment protects the right to keep and bear arms?", [CON], r"right of the people to keep and bear Arms"),
    ("n078", M, "factual", "Which powers are reserved to the states or the people?", [CON], r"reserved to the States respectively, or to the people"),
    ("n079", M, "factual", "How long do federal judges hold their offices?", [CON], r"during good Behaviou?r"),
    ("n080", M, "factual", "Can Congress pass bankruptcy laws?", [CON], r"uniform Laws on the subject of Bankruptcies"),
    ("n081", M, "factual", "By when must full operations of the Advanced Light Source upgrade start under the CHIPS Act?", [CHIPS], r"before September 30, 2029"),
    ("n082", M, "factual", "Which section of the CHIPS and Science Act covers risk and resilience research?", [CHIPS], r"SEC\. 10351\. RISK AND RESILIENCE RESEARCH"),
    ("n083", M, "factual", "Which section of the CHIPS and Science Act establishes the quadrennial science and technology review?", [CHIPS], r"QUADRENNIAL SCIENCE AND TECHNOLOGY REVIEW"),
    ("n084", M, "factual", "How does the CHIPS Act define microelectronics?", [CHIPS], r"The term .{1,3}microelectronics.{1,3} means"),
    ("n085", M, "factual", "Which section adds advanced communications research activities at NIST?", [CHIPS], r"ADVANCED COMMUNICATIONS RESEARCH ACTIVITIES"),
    ("n086", M, "factual", "How many jobs is the health care and social assistance sector projected to add over the next 10 years?", [ERP], r"2\.1 million jobs"),
    ("n087", M, "factual", "How much grid-connected battery capacity did the United States deploy in 2023?", [ERP], r"16 gigawatts"),
    ("n088", M, "factual", "How much grid-scale storage does the US need by 2050 to meet net zero goals?", [ERP], r"131 GW"),
    ("n089", M, "natural", "Can job openings keep falling without unemployment going up?", [ERP], r"flatter portion of the Beveridge curve"),
    # ---- plain text (RFC)
    ("n090", P, "factual", "What is proactive negotiation in HTTP?", [RFC], r"called .proactive negotiation"),
    ("n091", P, "factual", "Can a 304 Not Modified response contain content?", [RFC], r"304 response is terminated by the end of the header section; it cannot contain content"),
    ("n092", P, "factual", "Is the charset parameter of a media type case-sensitive?", [RFC], r"parameter value is defined as being case-insensitive"),
    ("n093", P, "factual", "Which URI is requested in RFC 9110's example HTTP/1.1 message exchange?", [RFC], r"http://www\.example\.com/hello\.txt"),
    ("n094", P, "factual", "Which RFC defines the Hyper Text Coffee Pot Control Protocol?", [RFC], r"Hyper Text Coffee Pot Control Protocol"),
    # ---- scanned (archive OCR text; image-only extracts count for their pages)
    ("n095", S, "factual", "Which relations across a normal shock are given in NACA Report 1135?", [TR], r"Rankine-Hugoniot"),
    ("n096", S, "factual", "Which book by Courant and Friedrichs does NACA Report 1135 cite?", [TR], r"Supersonic Flow and Shock Waves"),
    ("n097", S, "factual", "Which earlier NACA technical note does Report 1135 revise and extend?", [TR], r"NACA TN 1428|NACA TN 14_8"),
    ("n098", S, "factual", "Who wrote NACA Technical Note 1592, Compressible Flow Tables for Air?", [TN92], r"Burcher"),
    ("n099", S, "factual", "Over which range of Mach numbers are the NACA TN 1592 flow tables given?", [TN92], r"from 0 to 10\.0"),
    ("n100", S, "factual", "Who computed the earlier unpublished compressible flow table used at Langley?", [TN92], r"Vivi.n P\. Adair"),
    ("n101", S, "factual", "When was the NACA hypergeometric tables report signed off at Langley Field?", [TN16], r"May ?20, ?1948"),
    ("n102", S, "semantic", "Why are hodograph variables attractive for compressible potential flow?", [TN16], r"hodograph"),
    ("n103", S, "factual", "Which university was Stefan Bergman with when he wrote NACA TN 972?", [TN72], r"Brown University"),
    ("n104", S, "semantic", "When is the flow equation of elliptic type in Bergman's two-dimensional compressible flow note?", [TN72], r"$^"),  # visual only
    # ---- similar information in several documents
    ("n105", "multidoc", "multidoc", "What ratio of specific heats for air do the NACA compressible flow reports assume?", [TN92, TN16, TR],
     r"specific-heat ratio of 1\.400|taken as 1\.400|has been takenas1\.4|taken as 1\.4\b"),
    ("n106", "multidoc", "multidoc", "What is the purpose of the GOVERN function in NIST risk management frameworks?", [RMF, CSF],
     r"designed to be a cross-cutting function|The GOVERN Function provides|GOVERN \(GV\):"),
    ("n107", "multidoc", "multidoc", "Which documents describe cybersecurity supply chain risk management controls or outcomes?", [N53, CSF],
     r"SR-1 POLICY AND PROCEDURES|Cybersecurity Supply Chain Risk Management \(GV\.SC\)"),
    ("n108", "multidoc", "multidoc", "Which retrieval models in the corpus are evaluated on MS MARCO passage ranking?", [CB, SV, CP],
     r"MS MARCO"),
    ("n109", "multidoc", "multidoc", "Which papers report results on the GLUE benchmark?", [BERT, SB, RAG],
     r"GLUE"),
    # ---- unanswerable: verified by scanning the whole corpus for the key terms (no page may match)
    ("u01", "unanswerable", "unanswerable", "What is the boiling point of liquid nitrogen at atmospheric pressure?", ["*"], r"boiling point"),
    ("u02", "unanswerable", "unanswerable", "What is the population of Tokyo?", ["*"], r"population.{0,40}Tokyo|Tokyo.{0,40}population"),
    ("u03", "unanswerable", "unanswerable", "What is the top speed of a Boeing 747?", ["*"], r"Boeing 747|747.{0,30}(speed|mph|knots)"),
    ("u04", "unanswerable", "unanswerable", "What interest rate did the Federal Reserve set in March 2025?", ["*"], r"March 2025"),
    ("u05", "unanswerable", "unanswerable", "What key length does AES-512 use?", ["*"], r"AES-512"),
    ("u06", "unanswerable", "unanswerable", "How many seats does the Indian Lok Sabha have?", ["*"], r"Lok Sabha"),
    ("u07", "unanswerable", "unanswerable", "How do you bake sourdough bread?", ["*"], r"sourdough"),
    ("u08", "unanswerable", "unanswerable", "What is the melting point of tungsten?", ["*"], r"tungsten"),
    ("u09", "unanswerable", "unanswerable", "Who won the 2022 FIFA World Cup?", ["*"], r"2022.{0,40}World Cup|World Cup.{0,40}2022|FIFA"),
    ("u10", "unanswerable", "unanswerable", "What is the recommended dose of ibuprofen for adults?", ["*"], r"ibuprofen"),
]

# n072/n073: page 5 has the same amounts for an employee's 2019-or-earlier Form W-4 (not the asked W-4P),
# found during visual verification -> patterns restricted to the payee/W-4P wording.
# n091: the same sentence ending exists for 1xx responses (p126); pattern restricted to the 304 sentence.
# u02/u03/u09: "Tokyo" (a 1998 conference citation), "Boeing" (787 supply chain, a lecture) and "World Cup"
# (a 1986 example in RAG) occur in the corpus but no page answers these questions; patterns target the asked fact.
VISUAL = {"n104": {TN72: [26]}}  # page 26: "If M < 1 - that is, in the case of subsonic motion - ... elliptic type" (garbled text layer)

# Pages that match the pattern but do not answer the question (secondary-match review, before any search):
EXCLUDE = {
    "n010": {RAG: [17]},        # BART-large as a baseline, not as RAG's generator
    "n083": {CHIPS: [277, 278]},  # continuation of the section; the section number is not on these pages
    "n097": {TR: [21]},         # TN 1428 only in the reference list
    "n102": {TN16: [5]},        # mentions hodograph equations without saying why they are used
}
