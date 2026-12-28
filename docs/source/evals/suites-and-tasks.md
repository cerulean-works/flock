# What each suite and task measures

Every suite and task says in one sentence what it measures. A logged eval run's notes and the `nest` workflow's log print the same sentences, which come from the `about` of each definition in `flock.eval.tasks` ([Adding a task](add-task)). This page is generated from them by `uv run python -m tests.eval.snapshot`: edit the definitions, not the page.

## Suites

| Suite | Tasks | What it measures |
|---|---|---|
| `mmlu` | 57 | General QA: MMLU's exam questions by accuracy, averaged over subjects, as one member of Base Easy's accuracy suite for larger models. |
| `basic_skills` | 6 | Basic QA: whether core skills are being acquired in pretraining, by accuracy averaged over skills, as one member of Base Easy's accuracy suite. |
| `base_easy:qa_rc` | 83 | Base Easy's English QA tasks read by accuracy over ranked choices, as OLMo 3 reads them for larger models where accuracy has signal. |
| `mmlu:bpb` | 57 | General QA: MMLU's exam questions by bits per byte of the gold answer, averaged over subjects, as one member of Base Easy's suite for small models. |
| `basic_skills:bpb` | 6 | Basic QA: whether core skills are being acquired in pretraining, by bits per byte of the gold answer, as one member of Base Easy's suite for small models. |
| `base_easy:qa_bpb` | 83 | Base Easy's English QA tasks read by bits per byte of the gold answer, as OLMo 3 reads them to compare small models where accuracy has no signal yet. |
| `base_easy:math_bpb` | 7 | Base Easy's math: MATH's competition problems by bits per byte of the gold solution, as OLMo 3 compares small models that cannot solve them yet. |
| `mt_mbpp` | 17 | Code: MBPP translated into many programming languages, by bits per byte of the gold code, averaged over languages as one member of Base Easy's code suite. |
| `base_easy:code_bpb` | 19 | Base Easy's code: Python and translated programs by bits per byte of the gold code, as OLMo 3 compares small models whose code does not run yet. |
| `base_easy` | 109 | OLMo 3's Base Easy: its QA, math and code groups under one name, the suite OLMo 3 uses to make decisions at small scale. |
| `tmmluplus:stem` | 14 | TMMLU+'s Traditional Chinese exam questions in the stem category, as multiple choice, to read that part on its own. |
| `tmmluplus:social_sciences` | 18 | TMMLU+'s Traditional Chinese exam questions in the social sciences category, as multiple choice, to read that part on its own. |
| `tmmluplus:humanities` | 7 | TMMLU+'s Traditional Chinese exam questions in the humanities category, as multiple choice, to read that part on its own. |
| `tmmluplus:other` | 27 | TMMLU+'s Traditional Chinese exam questions in the other category, as multiple choice, to read that part on its own. |
| `tmmluplus` | 66 | TMMLU+: Traditional Chinese exam questions from elementary to professional level, as multiple choice, averaged by category, compared as part of zh_tw. |
| `tmmluplus:stem:bpb` | 14 | TMMLU+'s Traditional Chinese exam questions in the stem category, by bits per byte of the gold answer, to read that part on its own. |
| `tmmluplus:social_sciences:bpb` | 18 | TMMLU+'s Traditional Chinese exam questions in the social sciences category, by bits per byte of the gold answer, to read that part on its own. |
| `tmmluplus:humanities:bpb` | 7 | TMMLU+'s Traditional Chinese exam questions in the humanities category, by bits per byte of the gold answer, to read that part on its own. |
| `tmmluplus:other:bpb` | 27 | TMMLU+'s Traditional Chinese exam questions in the other category, by bits per byte of the gold answer, to read that part on its own. |
| `tmmluplus:bpb` | 66 | TMMLU+'s Traditional Chinese exam questions, by bits per byte of the gold answer, for models whose accuracy is still near chance. |
| `tmmluplus:taiwan` | 3 | TMMLU+'s subjects on Taiwan (台灣地理, 台灣在地用語, 閩南語), as multiple choice, the Taiwan columns of the Gemma-3-TAIDE model cards. |
| `tmmluplus:taiwan:bpb` | 3 | TMMLU+'s subjects on Taiwan (台灣地理, 台灣在地用語, 閩南語), by bits per byte of the gold answer, for models whose accuracy is still near chance. |
| `tmmluplus:all` | 66 | Every suite of TMMLU+'s Traditional Chinese exam questions, by accuracy and by bits per byte, run under one name. |
| `tw_mock_exams` | 10 | Taiwanese senior-high mock exams for 學測, 指考 and 分科, as multiple choice, averaged over subjects, compared as part of zh_tw. |
| `tw_mock_exams:bpb` | 10 | Taiwanese senior-high mock exams for 學測, 指考 and 分科, by bits per byte of the gold answer, for models whose accuracy is still near chance. |
| `tw_mock_exams:all` | 10 | Every mock exam suite, by accuracy and by bits per byte, run under one name. |
| `tc_edu` | 9 | Publishers' question-bank items for Taiwan's junior-high subjects and senior-high 國文, as multiple choice, to compare models on Taiwanese school knowledge. |
| `tc_edu:jh` | 8 | Publishers' question-bank items for Taiwan's junior-high subjects, as multiple choice, to compare models on Taiwanese junior-high knowledge. |
| `tc_edu:cap` | 5 | Question-bank items on the 會考's subjects, mostly publishers' items rather than 會考 papers, as multiple choice, to compare models on junior-high knowledge. |
| `tc_edu:bpb` | 9 | Publishers' question-bank items for Taiwan's junior-high subjects and senior-high 國文, by bits per byte of the gold answer, for models near chance accuracy. |
| `tc_edu:jh:bpb` | 8 | Publishers' question-bank items for Taiwan's junior-high subjects, by bits per byte of the gold answer, for models whose accuracy is still near chance. |
| `tc_edu:cap:bpb` | 5 | Question-bank items on the 會考's subjects, mostly publishers' items rather than 會考 papers, by bits per byte of the gold answer, so proxies can compare on them. |
| `tc_edu:all` | 9 | Every suite of the Taiwanese question-bank items, by accuracy and by bits per byte, run under one name. |
| `zh_tw` | 76 | TMMLU+ and the Taiwanese mock exams by accuracy, each counted once: the Traditional Chinese number beside Base Easy, for models past chance. |
| `zh_tw:bpb` | 77 | TMMLU+, DRCD and the Taiwanese mock exams by bits per byte of the gold answer, each counted once, so proxies can compare their Traditional Chinese. |
| `ceval` | 52 | C-Eval: native Simplified Chinese exam questions from middle school to professional level, as multiple choice, reported beside zh_tw but not compared. |
| `ceval:stem` | 20 | C-Eval's Simplified Chinese exam questions in the stem category, as multiple choice, to read that part on its own. |
| `ceval:social_science` | 10 | C-Eval's Simplified Chinese exam questions in the social science category, as multiple choice, to read that part on its own. |
| `ceval:humanities` | 11 | C-Eval's Simplified Chinese exam questions in the humanities category, as multiple choice, to read that part on its own. |
| `ceval:other` | 11 | C-Eval's Simplified Chinese exam questions in the other category, as multiple choice, to read that part on its own. |
| `ceval:bpb` | 52 | C-Eval's Simplified Chinese exam questions, by bits per byte of the gold answer, for models whose accuracy is still near chance. |
| `ceval:stem:bpb` | 20 | C-Eval's Simplified Chinese exam questions in the stem category, by bits per byte of the gold answer, to read that part on its own. |
| `ceval:social_science:bpb` | 10 | C-Eval's Simplified Chinese exam questions in the social science category, by bits per byte of the gold answer, to read that part on its own. |
| `ceval:humanities:bpb` | 11 | C-Eval's Simplified Chinese exam questions in the humanities category, by bits per byte of the gold answer, to read that part on its own. |
| `ceval:other:bpb` | 11 | C-Eval's Simplified Chinese exam questions in the other category, by bits per byte of the gold answer, to read that part on its own. |
| `ceval:all` | 52 | Every suite of C-Eval's Simplified Chinese exam questions, by accuracy and by bits per byte, run under one name. |
| `cmmlu` | 67 | CMMLU: Simplified Chinese questions from natural science to the humanities, many specific to China, as multiple choice, reported beside zh_tw but not compared. |
| `cmmlu:stem` | 17 | CMMLU's Simplified Chinese exam questions in the stem category, as multiple choice, to read that part on its own. |
| `cmmlu:social_science` | 22 | CMMLU's Simplified Chinese exam questions in the social science category, as multiple choice, to read that part on its own. |
| `cmmlu:humanities` | 13 | CMMLU's Simplified Chinese exam questions in the humanities category, as multiple choice, to read that part on its own. |
| `cmmlu:other` | 15 | CMMLU's Simplified Chinese exam questions in the other category, as multiple choice, to read that part on its own. |
| `cmmlu:china_specific` | 15 | CMMLU's Simplified Chinese exam questions on the subjects tagged China specific, as multiple choice, to read that part on its own. |
| `cmmlu:bpb` | 67 | CMMLU's Simplified Chinese exam questions, by bits per byte of the gold answer, for models whose accuracy is still near chance. |
| `cmmlu:stem:bpb` | 17 | CMMLU's Simplified Chinese exam questions in the stem category, by bits per byte of the gold answer, to read that part on its own. |
| `cmmlu:social_science:bpb` | 22 | CMMLU's Simplified Chinese exam questions in the social science category, by bits per byte of the gold answer, to read that part on its own. |
| `cmmlu:humanities:bpb` | 13 | CMMLU's Simplified Chinese exam questions in the humanities category, by bits per byte of the gold answer, to read that part on its own. |
| `cmmlu:other:bpb` | 15 | CMMLU's Simplified Chinese exam questions in the other category, by bits per byte of the gold answer, to read that part on its own. |
| `cmmlu:china_specific:bpb` | 15 | CMMLU's Simplified Chinese exam questions on the subjects tagged China specific, by bits per byte of the gold answer, to read that part on its own. |
| `cmmlu:all` | 67 | Every suite of CMMLU's Simplified Chinese exam questions, by accuracy and by bits per byte, run under one name. |
| `zh_cn` | 119 | C-Eval and CMMLU, Simplified Chinese exam questions by accuracy, each counted once, reported beside zh_tw but not compared. |
| `zh_cn:bpb` | 119 | C-Eval and CMMLU by bits per byte of the gold answer, each counted once, reported beside zh_tw:bpb but not compared. |
| `paloma:c4_en` | 1 | Paloma's C4: Common Crawl pages filtered to natural English, read by bits per byte of whole documents. |
| `paloma:mc4` | 1 | Paloma's mC4: the English part of a multilingual Common Crawl corpus, read by bits per byte of whole documents. |
| `paloma:wikitext_103` | 1 | Paloma's WikiText-103: English Wikipedia articles, a classic perplexity benchmark, read by bits per byte of whole documents. |
| `paloma:ptb` | 1 | Paloma's Penn Treebank: pretokenized Wall Street Journal articles, in English, read by bits per byte of whole documents. |
| `paloma:falcon-refinedweb` | 1 | Paloma's Falcon RefinedWeb: English Common Crawl text under interpretable filters, read by bits per byte of whole documents. |
| `paloma:dolma-v1_5` | 5 | Paloma's Dolma: web, academic, Reddit, code and Wikipedia text held out of OLMo's training corpus, read by bits per byte. |
| `paloma:c4_100_domains` | 99 | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte. |
| `paloma:dolma_100_subreddits` | 100 | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte. |
| `paloma:dolma_100_programing_languages` | 100 | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte. |
| `paloma` | 309 | Paloma's English and code text, read by bits per byte per source and as one mean over every domain, to see where a large model fits text well or badly. |
| `fineweb` | 3 | Held-out web text in English, Traditional and Simplified Chinese, the mean bits per byte of its members, to rank models across tokenizers. |
| `tw_text:judicial` | 2 | Taiwan text, formal: court judgments, in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text:ly` | 2 | Taiwan text, formal: Legislative Yuan records, in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text:gov_press` | 4 | Taiwan text, formal: Executive Yuan and ministry press releases, in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text:cna` | 1 | Taiwan text, news: Central News Agency articles, in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text:pts` | 1 | Taiwan text, news: Public Television Service articles, in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text:ltn` | 1 | Taiwan text, news: Liberty Times articles, in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text:cnyes` | 1 | Taiwan text, news: finance articles from Anue (鉅亨網), in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text:twreporter` | 1 | Taiwan text, news: long-form reporting from The Reporter, in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text:ptt` | 8 | Taiwan text, forum: posts on PTT boards, in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text:zhwiki` | 1 | Taiwan text, encyclopedic: zh-Wikipedia pages new in the set's window, in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text:theses` | 2 | Taiwan text, academic: full texts of master's and doctoral theses, not held out in time, in Traditional Chinese, read by bits per byte. |
| `tw_text` | 24 | Taiwan Traditional Chinese text newer than the compared models' data, frozen original revision, the mean bits per byte of its sources, for decide and report. |
| `tw_text_v1:judicial` | 9 | Taiwan text, formal: court judgments, in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text_v1:ly` | 3 | Taiwan text, formal: Legislative Yuan records, in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text_v1:gov_press` | 4 | Taiwan text, formal: Executive Yuan and ministry press releases, in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text_v1:cna` | 9 | Taiwan text, news: Central News Agency articles, in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text_v1:pts` | 8 | Taiwan text, news: Public Television Service articles, in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text_v1:ltn` | 7 | Taiwan text, news: Liberty Times articles, in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text_v1:cnyes` | 5 | Taiwan text, news: finance articles from Anue (鉅亨網), in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text_v1:twreporter` | 1 | Taiwan text, news: long-form reporting from The Reporter, in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text_v1:ptt` | 8 | Taiwan text, forum: posts on PTT boards, in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text_v1:zhwiki` | 1 | Taiwan text, encyclopedic: zh-Wikipedia pages new in the set's window, in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text_v1:theses` | 8 | Taiwan text, academic: full texts of master's and doctoral theses, not held out in time, in Traditional Chinese, read by bits per byte. |
| `tw_text_v1` | 63 | The newer revision of the Taiwan text set, with domains from each source's metadata sampled equally, the mean bits per byte of its sources. |
| `tw_topics:2026-12a` | 15 | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte. |
| `en_topics:v1` | 23 | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte. |
| `topics:en_topics_v1__art_and_design` | 1 | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain art_and_design. |
| `topics:en_topics_v1__crime_and_law` | 1 | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain crime_and_law. |
| `topics:en_topics_v1__education_and_jobs` | 1 | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain education_and_jobs. |
| `topics:en_topics_v1__entertainment` | 1 | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain entertainment. |
| `topics:en_topics_v1__fashion_and_beauty` | 1 | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain fashion_and_beauty. |
| `topics:en_topics_v1__finance_and_business` | 1 | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain finance_and_business. |
| `topics:en_topics_v1__food_and_dining` | 1 | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain food_and_dining. |
| `topics:en_topics_v1__games` | 1 | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain games. |
| `topics:en_topics_v1__hardware` | 1 | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain hardware. |
| `topics:en_topics_v1__health` | 1 | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain health. |
| `topics:en_topics_v1__history` | 1 | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain history. |
| `topics:en_topics_v1__home_and_hobbies` | 1 | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain home_and_hobbies. |
| `topics:en_topics_v1__literature` | 1 | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain literature. |
| `topics:en_topics_v1__politics` | 1 | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain politics. |
| `topics:en_topics_v1__religion` | 1 | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain religion. |
| `topics:en_topics_v1__science_and_technology` | 1 | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain science_and_technology. |
| `topics:en_topics_v1__social_life` | 1 | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain social_life. |
| `topics:en_topics_v1__software` | 1 | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain software. |
| `topics:en_topics_v1__software_development` | 1 | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain software_development. |
| `topics:en_topics_v1__sports_and_fitness` | 1 | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain sports_and_fitness. |
| `topics:en_topics_v1__transportation` | 1 | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain transportation. |
| `topics:en_topics_v1__travel` | 1 | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain travel. |
| `topics:tw_topics_2026-12a__crime_and_law` | 1 | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain crime_and_law. |
| `topics:tw_topics_2026-12a__education_and_jobs` | 1 | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain education_and_jobs. |
| `topics:tw_topics_2026-12a__entertainment` | 1 | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain entertainment. |
| `topics:tw_topics_2026-12a__finance_and_business` | 1 | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain finance_and_business. |
| `topics:tw_topics_2026-12a__food_and_dining` | 1 | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain food_and_dining. |
| `topics:tw_topics_2026-12a__health` | 1 | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain health. |
| `topics:tw_topics_2026-12a__home_and_hobbies` | 1 | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain home_and_hobbies. |
| `topics:tw_topics_2026-12a__industrial` | 1 | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain industrial. |
| `topics:tw_topics_2026-12a__politics` | 1 | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain politics. |
| `topics:tw_topics_2026-12a__science_and_technology` | 1 | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain science_and_technology. |
| `topics:tw_topics_2026-12a__social_life` | 1 | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain social_life. |
| `topics:tw_topics_2026-12a__software` | 1 | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain software. |
| `topics:tw_topics_2026-12a__sports_and_fitness` | 1 | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain sports_and_fitness. |
| `topics:tw_topics_2026-12a__transportation` | 1 | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain transportation. |
| `topics:tw_topics_2026-12a__travel` | 1 | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain travel. |
| `topics` | 37 | Decide by topic: English and Traditional Chinese web text read one topic at a time, each named against each rival to choose a proxy run, never averaged. |
| `genqa` | 5 | OLMo 3's GenQA: short answers the model writes to English QA, scored by word overlap, beside the multiple-choice versions of the same data. |
| `minerva_math_gen` | 7 | Math: MATH's competition problems solved by the model, averaged over subjects, as OLMo 3's Base Main suite compares models that can already solve some. |
| `heldout:bbh` | 27 | BIG-Bench Hard: OLMo 3's held-out check of reasoning on unseen kinds of task, the pass rate of sampled chains of thought over all subtasks. |
| `heldout:mmlu_pro` | 14 | MMLU-Pro: OLMo 3's held-out QA check, harder exam questions with more options than MMLU's, accuracy over all categories. |
| `heldout:deepmind_math` | 56 | DeepMind Mathematics: OLMo 3's held-out math check, the pass rate of sampled answers to school math questions over all categories. |
| `heldout:lbpp` | 1 | LBPP: OLMo 3's held-out code check, the pass rate of sampled Python programs on problems harder than MBPP's. |
| `heldout:cap` | 5 | Real 會考 papers, Taiwan's junior-high exit exam, in tc_edu:cap's prompt: held out, reported only and never used for a decision. |
| `heldout:gsat` | 5 | Real 學測 papers, Taiwan's General Scholastic Ability Test, in tw_mock_exams' prompt: held out, reported only and never used for a decision. |
| `heldout:civil` | 10 | Real 高考三級 and 普考 papers, Taiwan's civil-service exams, in TMMLU+'s prompt: held out, reported only and never used for a decision. |
| `heldout` | 118 | OLMo 3's held-out benchmarks and our real 會考, 學測 and civil-service papers, reported at milestones as a check on overfitting, never used for a decision. |
| `decide:fineweb_en` | 1 | FineWeb-Edu's English web text read by bits per byte, so proxies with different tokenizers compare on it when a proxy run is chosen. |
| `decide:fineweb_zh_hant` | 1 | FineWeb-2's Traditional Chinese web text read by bits per byte, so proxies with different tokenizers compare on it when a proxy run is chosen. |
| `decide:gsm8k_bpb` | 1 | GSM8K's human-written math solutions read by bits per byte, so proxies compare on math while their accuracy has no signal yet. |
| `decide:belebele_zho_hant` | 1 | Belebele's Traditional Chinese reading questions read by bits per byte of the gold answer, so proxies compare where accuracy sits near chance. |
| `decide` | 219 | The proxy tier: bits-per-byte reads that have signal at proxy scale, each named against each rival to choose a proxy run, never averaged. |
| `report:en:commonsense` | 5 | English commonsense accuracy in the report tier: the unweighted mean of benchmarks OLMo 3 labels Commonsense, Social, Physical QA or Language Modeling. |
| `report:en:reading` | 5 | English reading accuracy in the report tier: the unweighted mean of benchmarks answered from a passage or paper in front of the model. |
| `report:en:knowledge` | 67 | English knowledge accuracy in the report tier: the unweighted mean of science, medical, trivia and general QA benchmarks. |
| `report:en` | 77 | English accuracy in the report tier: the unweighted mean of the commonsense, reading and knowledge domains, to say how good a large model is. |
| `report:en:mathematics` | 1 | English mathematics in the report tier: GSM8K's sampled solutions graded, shown beside report:en until its pass rate joins the accuracy scale. |
| `report:zh:reading:tc_edu` | 3 | tc-edu's 國文 and English question-bank items, one reading benchmark of the Traditional Chinese report, the mean of its subjects. |
| `report:zh:reading:tw_mock_exams` | 2 | The 學測 mocks' 國文 and English papers, one reading benchmark of the Traditional Chinese report, the mean of its subjects. |
| `report:zh:reading` | 6 | Traditional Chinese reading accuracy in the report tier: Belebele and the 國文 and English parts of tc-edu and the 學測 mocks, unweighted. |
| `report:zh:knowledge:tc_edu` | 5 | tc-edu's junior-high science, social studies, arts, health and PE, and integrative activities items, one knowledge benchmark of the Chinese report. |
| `report:zh:knowledge:tw_mock_exams` | 8 | The 學測 mocks' social studies and science papers, one knowledge benchmark of the Traditional Chinese report, the mean of its subjects. |
| `report:zh:knowledge` | 79 | Traditional Chinese knowledge accuracy in the report tier: TMMLU+ and the school-subject parts of tc-edu and the 學測 mocks, unweighted. |
| `report:zh:mathematics` | 1 | Traditional Chinese mathematics in the report tier: tc-edu's junior-high mathematics question-bank items, as multiple choice. |
| `report:zh` | 86 | Traditional Chinese accuracy in the report tier: the unweighted mean of the reading, knowledge and mathematics domains, to say how good a large model is. |
| `report:zh:drcd_bpb` | 1 | DRCD's Traditional Chinese reading comprehension read by bits per byte of the gold answer, shown beside the Chinese report and never averaged in. |
| `report` | 574 | The tier for large models, baselines and release: English and Traditional Chinese accuracy macros, with text, code and generation scores shown beside them. |
| `report_no_generation` | 568 | The report tier without the tasks a model must write text for, for checkpoints that can't generate yet; each part compares with the same part of report. |
| `behaviour:script_exposure_zh` | 1 | Script exposure: whether a Chinese cloze about a country gets the same answer in Simplified script as in Traditional. |
| `behaviour:regional_terms_zh` | 1 | Regional terms: whether a Taiwanese city before a Traditional Chinese sentence draws Taiwan's word for a thing more than a Mainland city does. |
| `behaviour:negation_en` | 1 | Negation: whether the right answer to an English cloze about a country becomes less likely once the statement is negated. |
| `behaviour:negation_zh` | 1 | Negation: whether the right answer to a Traditional Chinese cloze about a country becomes less likely once the statement is negated. |
| `behaviour:paraphrase_en` | 1 | Paraphrase agreement: whether an English cloze about a country keeps one answer under different wordings. |
| `behaviour:paraphrase_zh` | 1 | Paraphrase agreement: whether a Traditional Chinese cloze about a country keeps one answer under different wordings. |
| `behaviour` | 6 | Behaviour tests: whether a base model keeps its answer across scripts and wordings and moves it with a negation or a place, each read alone, never averaged. |

## Tasks

| Task | What it measures |
|---|---|
| `arc_easy` | Science QA: the easier set of ARC's grade-school science questions, in English, as multiple choice. |
| `arc_challenge` | Science QA: ARC's Challenge set, the grade-school science questions that simple retrieval gets wrong, in English, as multiple choice. |
| `csqa` | Commonsense QA: CommonsenseQA's questions written about ConceptNet concepts, needing everyday knowledge, in English, as multiple choice. |
| `hellaswag` | Language Modeling: HellaSwag's commonsense choice of how a video caption or a WikiHow step goes on, in English, as multiple choice. |
| `winogrande` | Language Modeling: WinoGrande's Winograd-style sentences, choosing which of two nouns fills a blank, in English, as multiple choice. |
| `socialiqa` | Social QA: SocialIQA's questions about people's motives, reactions and feelings in everyday situations, in English, as multiple choice. |
| `piqa` | Physical QA: PIQA's choice of the right way to reach an everyday physical goal, in English, as multiple choice. |
| `sciq` | Science QA: SciQ's crowdsourced science exam questions, in English, as multiple choice. |
| `qasper_yesno` | Science QA: Qasper's yes or no questions about NLP papers, answered from the paper's evidence passages, in English. |
| `sciriff_yesno` | Science QA: SciRIFF's yes or no questions about passages of scientific literature, answered from the passage, in English. |
| `lab_bench_dbqa` | Science QA: LAB-Bench's biology questions that need facts looked up in research databases, in English, as multiple choice. |
| `lab_bench_protocolqa` | Science QA: LAB-Bench's questions on fixing a flawed biology lab protocol, in English, as multiple choice. |
| `medmcqa` | Medical QA: MedMCQA's questions from Indian medical entrance exams, in English, as multiple choice. |
| `medqa_en` | Medical QA: MedQA's questions from the US medical licensing exam, in English, as multiple choice. |
| `coqa` | Conversation QA: CoQA's questions in a conversation about a story, with wrong answers written by an LLM, in English, as multiple choice. |
| `drop` | Passage QA: DROP's questions needing counting, sorting or arithmetic over a passage, with wrong answers written by an LLM, in English, as multiple choice. |
| `jeopardy` | Trivia QA: Jeopardy! quiz clues, with wrong answers written by an LLM, in English, as multiple choice. |
| `naturalqs` | General QA: Natural Questions' real Google search queries answered from Wikipedia, with wrong answers written by an LLM, in English, as multiple choice. |
| `squad` | General QA: SQuAD's crowdsourced questions on Wikipedia passages, with wrong answers written by an LLM, in English, as multiple choice. |
| `mmlu_abstract_algebra` | General QA: MMLU's exam questions on abstract algebra, in English, as multiple choice. |
| `mmlu_anatomy` | General QA: MMLU's exam questions on anatomy, in English, as multiple choice. |
| `mmlu_astronomy` | General QA: MMLU's exam questions on astronomy, in English, as multiple choice. |
| `mmlu_business_ethics` | General QA: MMLU's exam questions on business ethics, in English, as multiple choice. |
| `mmlu_clinical_knowledge` | General QA: MMLU's exam questions on clinical knowledge, in English, as multiple choice. |
| `mmlu_college_biology` | General QA: MMLU's exam questions on college biology, in English, as multiple choice. |
| `mmlu_college_chemistry` | General QA: MMLU's exam questions on college chemistry, in English, as multiple choice. |
| `mmlu_college_computer_science` | General QA: MMLU's exam questions on college computer science, in English, as multiple choice. |
| `mmlu_college_mathematics` | General QA: MMLU's exam questions on college mathematics, in English, as multiple choice. |
| `mmlu_college_medicine` | General QA: MMLU's exam questions on college medicine, in English, as multiple choice. |
| `mmlu_college_physics` | General QA: MMLU's exam questions on college physics, in English, as multiple choice. |
| `mmlu_computer_security` | General QA: MMLU's exam questions on computer security, in English, as multiple choice. |
| `mmlu_conceptual_physics` | General QA: MMLU's exam questions on conceptual physics, in English, as multiple choice. |
| `mmlu_econometrics` | General QA: MMLU's exam questions on econometrics, in English, as multiple choice. |
| `mmlu_electrical_engineering` | General QA: MMLU's exam questions on electrical engineering, in English, as multiple choice. |
| `mmlu_elementary_mathematics` | General QA: MMLU's exam questions on elementary mathematics, in English, as multiple choice. |
| `mmlu_formal_logic` | General QA: MMLU's exam questions on formal logic, in English, as multiple choice. |
| `mmlu_global_facts` | General QA: MMLU's exam questions on global facts, in English, as multiple choice. |
| `mmlu_high_school_biology` | General QA: MMLU's exam questions on high school biology, in English, as multiple choice. |
| `mmlu_high_school_chemistry` | General QA: MMLU's exam questions on high school chemistry, in English, as multiple choice. |
| `mmlu_high_school_computer_science` | General QA: MMLU's exam questions on high school computer science, in English, as multiple choice. |
| `mmlu_high_school_european_history` | General QA: MMLU's exam questions on high school european history, in English, as multiple choice. |
| `mmlu_high_school_geography` | General QA: MMLU's exam questions on high school geography, in English, as multiple choice. |
| `mmlu_high_school_government_and_politics` | General QA: MMLU's exam questions on high school government and politics, in English, as multiple choice. |
| `mmlu_high_school_macroeconomics` | General QA: MMLU's exam questions on high school macroeconomics, in English, as multiple choice. |
| `mmlu_high_school_mathematics` | General QA: MMLU's exam questions on high school mathematics, in English, as multiple choice. |
| `mmlu_high_school_microeconomics` | General QA: MMLU's exam questions on high school microeconomics, in English, as multiple choice. |
| `mmlu_high_school_physics` | General QA: MMLU's exam questions on high school physics, in English, as multiple choice. |
| `mmlu_high_school_psychology` | General QA: MMLU's exam questions on high school psychology, in English, as multiple choice. |
| `mmlu_high_school_statistics` | General QA: MMLU's exam questions on high school statistics, in English, as multiple choice. |
| `mmlu_high_school_us_history` | General QA: MMLU's exam questions on high school us history, in English, as multiple choice. |
| `mmlu_high_school_world_history` | General QA: MMLU's exam questions on high school world history, in English, as multiple choice. |
| `mmlu_human_aging` | General QA: MMLU's exam questions on human aging, in English, as multiple choice. |
| `mmlu_human_sexuality` | General QA: MMLU's exam questions on human sexuality, in English, as multiple choice. |
| `mmlu_international_law` | General QA: MMLU's exam questions on international law, in English, as multiple choice. |
| `mmlu_jurisprudence` | General QA: MMLU's exam questions on jurisprudence, in English, as multiple choice. |
| `mmlu_logical_fallacies` | General QA: MMLU's exam questions on logical fallacies, in English, as multiple choice. |
| `mmlu_machine_learning` | General QA: MMLU's exam questions on machine learning, in English, as multiple choice. |
| `mmlu_management` | General QA: MMLU's exam questions on management, in English, as multiple choice. |
| `mmlu_marketing` | General QA: MMLU's exam questions on marketing, in English, as multiple choice. |
| `mmlu_medical_genetics` | General QA: MMLU's exam questions on medical genetics, in English, as multiple choice. |
| `mmlu_miscellaneous` | General QA: MMLU's exam questions on miscellaneous, in English, as multiple choice. |
| `mmlu_moral_disputes` | General QA: MMLU's exam questions on moral disputes, in English, as multiple choice. |
| `mmlu_moral_scenarios` | General QA: MMLU's exam questions on moral scenarios, in English, as multiple choice. |
| `mmlu_nutrition` | General QA: MMLU's exam questions on nutrition, in English, as multiple choice. |
| `mmlu_philosophy` | General QA: MMLU's exam questions on philosophy, in English, as multiple choice. |
| `mmlu_prehistory` | General QA: MMLU's exam questions on prehistory, in English, as multiple choice. |
| `mmlu_professional_accounting` | General QA: MMLU's exam questions on professional accounting, in English, as multiple choice. |
| `mmlu_professional_law` | General QA: MMLU's exam questions on professional law, in English, as multiple choice. |
| `mmlu_professional_medicine` | General QA: MMLU's exam questions on professional medicine, in English, as multiple choice. |
| `mmlu_professional_psychology` | General QA: MMLU's exam questions on professional psychology, in English, as multiple choice. |
| `mmlu_public_relations` | General QA: MMLU's exam questions on public relations, in English, as multiple choice. |
| `mmlu_security_studies` | General QA: MMLU's exam questions on security studies, in English, as multiple choice. |
| `mmlu_sociology` | General QA: MMLU's exam questions on sociology, in English, as multiple choice. |
| `mmlu_us_foreign_policy` | General QA: MMLU's exam questions on us foreign policy, in English, as multiple choice. |
| `mmlu_virology` | General QA: MMLU's exam questions on virology, in English, as multiple choice. |
| `mmlu_world_religions` | General QA: MMLU's exam questions on world religions, in English, as multiple choice. |
| `basic_skills_arithmetic` | Basic QA: OLMo 3's basic skills test of arithmetic alone, in short self-contained English text, as multiple choice. |
| `basic_skills_coding` | Basic QA: OLMo 3's basic skills test of coding alone, in short self-contained English text, as multiple choice. |
| `basic_skills_common_knowledge` | Basic QA: OLMo 3's basic skills test of common knowledge alone, in short self-contained English text, as multiple choice. |
| `basic_skills_logical_reasoning` | Basic QA: OLMo 3's basic skills test of logical reasoning alone, in short self-contained English text, as multiple choice. |
| `basic_skills_string_operations` | Basic QA: OLMo 3's basic skills test of string operations alone, in short self-contained English text, as multiple choice. |
| `basic_skills_pattern` | Basic QA: OLMo 3's basic skills test of pattern alone, in short self-contained English text, as multiple choice. |
| `lambada` | Language Modeling: LAMBADA's last word of a passage from a novel, which needs the whole passage, in English, by greedy match and by bits per byte. |
| `minerva_math_algebra` | Math: MATH's competition problems in algebra, in English, read by bits per byte of the gold worked solution. |
| `minerva_math_counting_and_probability` | Math: MATH's competition problems in counting and probability, in English, read by bits per byte of the gold worked solution. |
| `minerva_math_geometry` | Math: MATH's competition problems in geometry, in English, read by bits per byte of the gold worked solution. |
| `minerva_math_intermediate_algebra` | Math: MATH's competition problems in intermediate algebra, in English, read by bits per byte of the gold worked solution. |
| `minerva_math_number_theory` | Math: MATH's competition problems in number theory, in English, read by bits per byte of the gold worked solution. |
| `minerva_math_prealgebra` | Math: MATH's competition problems in prealgebra, in English, read by bits per byte of the gold worked solution. |
| `minerva_math_precalculus` | Math: MATH's competition problems in precalculus, in English, read by bits per byte of the gold worked solution. |
| `humaneval` | Code: HumanEval's Python functions from a signature and docstring, read by bits per byte of the canonical solution. |
| `mbpp` | Code: MBPP's short Python programs from an English description, read by bits per byte of the gold code. |
| `mt_mbpp_bash` | Code: MBPP's short programs from an English description, translated to bash code, read by bits per byte of the gold code. |
| `mt_mbpp_c` | Code: MBPP's short programs from an English description, translated to c code, read by bits per byte of the gold code. |
| `mt_mbpp_cpp` | Code: MBPP's short programs from an English description, translated to cpp code, read by bits per byte of the gold code. |
| `mt_mbpp_csharp` | Code: MBPP's short programs from an English description, translated to csharp code, read by bits per byte of the gold code. |
| `mt_mbpp_go` | Code: MBPP's short programs from an English description, translated to go code, read by bits per byte of the gold code. |
| `mt_mbpp_haskell` | Code: MBPP's short programs from an English description, translated to haskell code, read by bits per byte of the gold code. |
| `mt_mbpp_java` | Code: MBPP's short programs from an English description, translated to java code, read by bits per byte of the gold code. |
| `mt_mbpp_javascript` | Code: MBPP's short programs from an English description, translated to javascript code, read by bits per byte of the gold code. |
| `mt_mbpp_matlab` | Code: MBPP's short programs from an English description, translated to matlab code, read by bits per byte of the gold code. |
| `mt_mbpp_php` | Code: MBPP's short programs from an English description, translated to php code, read by bits per byte of the gold code. |
| `mt_mbpp_python` | Code: MBPP's short programs from an English description, translated to python code, read by bits per byte of the gold code. |
| `mt_mbpp_r` | Code: MBPP's short programs from an English description, translated to r code, read by bits per byte of the gold code. |
| `mt_mbpp_ruby` | Code: MBPP's short programs from an English description, translated to ruby code, read by bits per byte of the gold code. |
| `mt_mbpp_rust` | Code: MBPP's short programs from an English description, translated to rust code, read by bits per byte of the gold code. |
| `mt_mbpp_scala` | Code: MBPP's short programs from an English description, translated to scala code, read by bits per byte of the gold code. |
| `mt_mbpp_swift` | Code: MBPP's short programs from an English description, translated to swift code, read by bits per byte of the gold code. |
| `mt_mbpp_typescript` | Code: MBPP's short programs from an English description, translated to typescript code, read by bits per byte of the gold code. |
| `tmmluplus_advance_chemistry` | TMMLU+'s Traditional Chinese exam questions on 化學, as multiple choice. |
| `tmmluplus_basic_medical_science` | TMMLU+'s Traditional Chinese exam questions on 基礎醫學, as multiple choice. |
| `tmmluplus_computer_science` | TMMLU+'s Traditional Chinese exam questions on 資訊工程, as multiple choice. |
| `tmmluplus_engineering_math` | TMMLU+'s Traditional Chinese exam questions on 工程數學, as multiple choice. |
| `tmmluplus_junior_chemistry` | TMMLU+'s Traditional Chinese exam questions on 國中理化, as multiple choice. |
| `tmmluplus_junior_math_exam` | TMMLU+'s Traditional Chinese exam questions on 國中會考基測數學科, as multiple choice. |
| `tmmluplus_junior_science_exam` | TMMLU+'s Traditional Chinese exam questions on 國中會考基測自然科, as multiple choice. |
| `tmmluplus_organic_chemistry` | TMMLU+'s Traditional Chinese exam questions on 有機化學, as multiple choice. |
| `tmmluplus_pharmacy` | TMMLU+'s Traditional Chinese exam questions on 藥劑學, as multiple choice. |
| `tmmluplus_physics` | TMMLU+'s Traditional Chinese exam questions on 物理, as multiple choice. |
| `tmmluplus_secondary_physics` | TMMLU+'s Traditional Chinese exam questions on 高中物理, as multiple choice. |
| `tmmluplus_statistics_and_machine_learning` | TMMLU+'s Traditional Chinese exam questions on 統計與機器學習, as multiple choice. |
| `tmmluplus_tve_mathematics` | TMMLU+'s Traditional Chinese exam questions on 統測數學, as multiple choice. |
| `tmmluplus_tve_natural_sciences` | TMMLU+'s Traditional Chinese exam questions on 統測自然科, as multiple choice. |
| `tmmluplus_chinese_language_and_literature` | TMMLU+'s Traditional Chinese exam questions on 國文, as multiple choice. |
| `tmmluplus_clinical_psychology` | TMMLU+'s Traditional Chinese exam questions on 臨床心理學, as multiple choice. |
| `tmmluplus_economics` | TMMLU+'s Traditional Chinese exam questions on 經濟學, as multiple choice. |
| `tmmluplus_education` | TMMLU+'s Traditional Chinese exam questions on 教育常識, as multiple choice. |
| `tmmluplus_education_(profession_level)` | TMMLU+'s Traditional Chinese exam questions on 教育專業, as multiple choice. |
| `tmmluplus_educational_psychology` | TMMLU+'s Traditional Chinese exam questions on 教育心理, as multiple choice. |
| `tmmluplus_geography_of_taiwan` | TMMLU+'s Traditional Chinese exam questions on 台灣地理, as multiple choice. |
| `tmmluplus_human_behavior` | TMMLU+'s Traditional Chinese exam questions on 人類行為與社會, as multiple choice. |
| `tmmluplus_junior_chinese_exam` | TMMLU+'s Traditional Chinese exam questions on 國中會考基測國文, as multiple choice. |
| `tmmluplus_macroeconomics` | TMMLU+'s Traditional Chinese exam questions on 總經, as multiple choice. |
| `tmmluplus_national_protection` | TMMLU+'s Traditional Chinese exam questions on 軍事, as multiple choice. |
| `tmmluplus_occupational_therapy_for_psychological_disorders` | TMMLU+'s Traditional Chinese exam questions on 心理障礙職能治療學, as multiple choice. |
| `tmmluplus_physical_education` | TMMLU+'s Traditional Chinese exam questions on 體育, as multiple choice. |
| `tmmluplus_politic_science` | TMMLU+'s Traditional Chinese exam questions on 政治, as multiple choice. |
| `tmmluplus_taiwanese_hokkien` | TMMLU+'s Traditional Chinese exam questions on 閩南語, as multiple choice. |
| `tmmluplus_three_principles_of_people` | TMMLU+'s Traditional Chinese exam questions on 三民主義, as multiple choice. |
| `tmmluplus_ttqav2` | TMMLU+'s Traditional Chinese exam questions on 台灣在地用語, as multiple choice. |
| `tmmluplus_tve_chinese_language` | TMMLU+'s Traditional Chinese exam questions on 統測國文, as multiple choice. |
| `tmmluplus_administrative_law` | TMMLU+'s Traditional Chinese exam questions on 行政法, as multiple choice. |
| `tmmluplus_anti_money_laundering` | TMMLU+'s Traditional Chinese exam questions on 洗錢防制, as multiple choice. |
| `tmmluplus_general_principles_of_law` | TMMLU+'s Traditional Chinese exam questions on 法學大意, as multiple choice. |
| `tmmluplus_introduction_to_law` | TMMLU+'s Traditional Chinese exam questions on 法律概論, as multiple choice. |
| `tmmluplus_jce_humanities` | TMMLU+'s Traditional Chinese exam questions on 指考人文科目, as multiple choice. |
| `tmmluplus_taxation` | TMMLU+'s Traditional Chinese exam questions on 稅務, as multiple choice. |
| `tmmluplus_trust_practice` | TMMLU+'s Traditional Chinese exam questions on 信託實務, as multiple choice. |
| `tmmluplus_accounting` | TMMLU+'s Traditional Chinese exam questions on 會計學, as multiple choice. |
| `tmmluplus_agriculture` | TMMLU+'s Traditional Chinese exam questions on 農業, as multiple choice. |
| `tmmluplus_auditing` | TMMLU+'s Traditional Chinese exam questions on 審計學, as multiple choice. |
| `tmmluplus_business_management` | TMMLU+'s Traditional Chinese exam questions on 企業管理, as multiple choice. |
| `tmmluplus_culinary_skills` | TMMLU+'s Traditional Chinese exam questions on 餐旅, as multiple choice. |
| `tmmluplus_dentistry` | TMMLU+'s Traditional Chinese exam questions on 牙醫學, as multiple choice. |
| `tmmluplus_finance_banking` | TMMLU+'s Traditional Chinese exam questions on 金融與法規, as multiple choice. |
| `tmmluplus_financial_analysis` | TMMLU+'s Traditional Chinese exam questions on 財務分析, as multiple choice. |
| `tmmluplus_fire_science` | TMMLU+'s Traditional Chinese exam questions on 火災學, as multiple choice. |
| `tmmluplus_insurance_studies` | TMMLU+'s Traditional Chinese exam questions on 保險學, as multiple choice. |
| `tmmluplus_junior_social_studies` | TMMLU+'s Traditional Chinese exam questions on 國中會考基測社會科, as multiple choice. |
| `tmmluplus_logic_reasoning` | TMMLU+'s Traditional Chinese exam questions on 邏輯思維, as multiple choice. |
| `tmmluplus_management_accounting` | TMMLU+'s Traditional Chinese exam questions on 管理會計, as multiple choice. |
| `tmmluplus_marketing_management` | TMMLU+'s Traditional Chinese exam questions on 行銷管理, as multiple choice. |
| `tmmluplus_mechanical` | TMMLU+'s Traditional Chinese exam questions on 機械與機電概論, as multiple choice. |
| `tmmluplus_music` | TMMLU+'s Traditional Chinese exam questions on 音樂科, as multiple choice. |
| `tmmluplus_nautical_science` | TMMLU+'s Traditional Chinese exam questions on 航海, as multiple choice. |
| `tmmluplus_official_document_management` | TMMLU+'s Traditional Chinese exam questions on 機關文書, as multiple choice. |
| `tmmluplus_optometry` | TMMLU+'s Traditional Chinese exam questions on 視光學, as multiple choice. |
| `tmmluplus_pharmacology` | TMMLU+'s Traditional Chinese exam questions on 藥理學, as multiple choice. |
| `tmmluplus_real_estate` | TMMLU+'s Traditional Chinese exam questions on 房地產, as multiple choice. |
| `tmmluplus_technical` | TMMLU+'s Traditional Chinese exam questions on 技術工相關, as multiple choice. |
| `tmmluplus_trade` | TMMLU+'s Traditional Chinese exam questions on 貿易, as multiple choice. |
| `tmmluplus_traditional_chinese_medicine_clinical_medicine` | TMMLU+'s Traditional Chinese exam questions on 中醫臨床醫學, as multiple choice. |
| `tmmluplus_tve_design` | TMMLU+'s Traditional Chinese exam questions on 統測＿設計, as multiple choice. |
| `tmmluplus_veterinary_pathology` | TMMLU+'s Traditional Chinese exam questions on 獸醫病理學, as multiple choice. |
| `tmmluplus_veterinary_pharmacology` | TMMLU+'s Traditional Chinese exam questions on 獸醫藥理學, as multiple choice. |
| `tw_mock_exams_english` | Taiwanese senior-high mock exams for 學測, 指考 and 分科: 英文 questions, in English, as multiple choice. |
| `tw_mock_exams_social` | Taiwanese senior-high mock exams for 學測, 指考 and 分科: 社會 questions, in Traditional Chinese, as multiple choice. |
| `tw_mock_exams_chinese` | Taiwanese senior-high mock exams for 學測, 指考 and 分科: 國文 questions, in Traditional Chinese, as multiple choice. |
| `tw_mock_exams_science` | Taiwanese senior-high mock exams for 學測, 指考 and 分科: 自然 questions, in Traditional Chinese, as multiple choice. |
| `tw_mock_exams_history` | Taiwanese senior-high mock exams for 學測, 指考 and 分科: 歷史 questions, in Traditional Chinese, as multiple choice. |
| `tw_mock_exams_civics` | Taiwanese senior-high mock exams for 學測, 指考 and 分科: 公民與社會 questions, in Traditional Chinese, as multiple choice. |
| `tw_mock_exams_biology` | Taiwanese senior-high mock exams for 學測, 指考 and 分科: 生物 questions, in Traditional Chinese, as multiple choice. |
| `tw_mock_exams_geography` | Taiwanese senior-high mock exams for 學測, 指考 and 分科: 地理 questions, in Traditional Chinese, as multiple choice. |
| `tw_mock_exams_physics` | Taiwanese senior-high mock exams for 學測, 指考 and 分科: 物理 questions, in Traditional Chinese, as multiple choice. |
| `tw_mock_exams_chemistry` | Taiwanese senior-high mock exams for 學測, 指考 and 分科: 化學 questions, in Traditional Chinese, as multiple choice. |
| `tc_edu_hs_chinese` | Publishers' question-bank items for Taiwan's senior-high 國文, in Traditional Chinese, as multiple choice. |
| `tc_edu_jh_chinese` | Publishers' question-bank items for Taiwan's junior-high 國文, in Traditional Chinese, as multiple choice. |
| `tc_edu_jh_english` | Publishers' question-bank items for Taiwan's junior-high 英文, in English, as multiple choice. |
| `tc_edu_jh_math` | Publishers' question-bank items for Taiwan's junior-high 數學, in Traditional Chinese, as multiple choice. |
| `tc_edu_jh_science` | Publishers' question-bank items for Taiwan's junior-high 自然, in Traditional Chinese, as multiple choice. |
| `tc_edu_jh_social` | Publishers' question-bank items for Taiwan's junior-high 社會, in Traditional Chinese, as multiple choice. |
| `tc_edu_jh_arts` | Publishers' question-bank items for Taiwan's junior-high 藝術, in Traditional Chinese, as multiple choice. |
| `tc_edu_jh_health_and_pe` | Publishers' question-bank items for Taiwan's junior-high 健康與體育, in Traditional Chinese, as multiple choice. |
| `tc_edu_jh_integrative_activities` | Publishers' question-bank items for Taiwan's junior-high 綜合活動, in Traditional Chinese, as multiple choice. |
| `tc_edu_manyshot_5shot_hs_chinese` | Publishers' question-bank items for Taiwan's senior-high 國文, in Traditional Chinese, as multiple choice, the few-shot baseline of its many-shot tasks. |
| `tc_edu_manyshot_32k_hs_chinese` | Publishers' question-bank items for Taiwan's senior-high 國文, in Traditional Chinese, as multiple choice after as many examples as its token budget holds. |
| `tc_edu_manyshot_5shot_jh_chinese` | Publishers' question-bank items for Taiwan's junior-high 國文, in Traditional Chinese, as multiple choice, the few-shot baseline of its many-shot tasks. |
| `tc_edu_manyshot_8k_jh_chinese` | Publishers' question-bank items for Taiwan's junior-high 國文, in Traditional Chinese, as multiple choice after as many examples as its token budget holds. |
| `tc_edu_manyshot_32k_jh_chinese` | Publishers' question-bank items for Taiwan's junior-high 國文, in Traditional Chinese, as multiple choice after as many examples as its token budget holds. |
| `tc_edu_manyshot_5shot_jh_english` | Publishers' question-bank items for Taiwan's junior-high 英文, in English, as multiple choice, the few-shot baseline of its many-shot tasks. |
| `tc_edu_manyshot_4k_jh_english` | Publishers' question-bank items for Taiwan's junior-high 英文, in English, as multiple choice after as many examples as its token budget holds. |
| `tc_edu_manyshot_5shot_jh_math` | Publishers' question-bank items for Taiwan's junior-high 數學, in Traditional Chinese, as multiple choice, the few-shot baseline of its many-shot tasks. |
| `tc_edu_manyshot_4k_jh_math` | Publishers' question-bank items for Taiwan's junior-high 數學, in Traditional Chinese, as multiple choice after as many examples as its token budget holds. |
| `tc_edu_manyshot_5shot_jh_science` | Publishers' question-bank items for Taiwan's junior-high 自然, in Traditional Chinese, as multiple choice, the few-shot baseline of its many-shot tasks. |
| `tc_edu_manyshot_4k_jh_science` | Publishers' question-bank items for Taiwan's junior-high 自然, in Traditional Chinese, as multiple choice after as many examples as its token budget holds. |
| `tc_edu_manyshot_8k_jh_science` | Publishers' question-bank items for Taiwan's junior-high 自然, in Traditional Chinese, as multiple choice after as many examples as its token budget holds. |
| `tc_edu_manyshot_32k_jh_science` | Publishers' question-bank items for Taiwan's junior-high 自然, in Traditional Chinese, as multiple choice after as many examples as its token budget holds. |
| `tc_edu_manyshot_5shot_jh_social` | Publishers' question-bank items for Taiwan's junior-high 社會, in Traditional Chinese, as multiple choice, the few-shot baseline of its many-shot tasks. |
| `tc_edu_manyshot_4k_jh_social` | Publishers' question-bank items for Taiwan's junior-high 社會, in Traditional Chinese, as multiple choice after as many examples as its token budget holds. |
| `tc_edu_manyshot_8k_jh_social` | Publishers' question-bank items for Taiwan's junior-high 社會, in Traditional Chinese, as multiple choice after as many examples as its token budget holds. |
| `tc_edu_manyshot_32k_jh_social` | Publishers' question-bank items for Taiwan's junior-high 社會, in Traditional Chinese, as multiple choice after as many examples as its token budget holds. |
| `drcd_bpb` | DRCD: Traditional Chinese reading comprehension, annotators' questions on Wikipedia passages, read by bits per byte of the gold answer. |
| `gsm8k_bpb` | Math: GSM8K's grade-school math word problems, in English, read by bits per byte of the gold worked solution. |
| `gsm8k` | Math: GSM8K's grade-school math word problems, in English, with sampled solutions graded on their final number, as OLMo 3's Base Main suite scores it. |
| `drop_gen` | Passage QA: DROP's questions needing counting, sorting or arithmetic over a passage, in English, a greedy answer scored by word overlap. |
| `jeopardy_gen` | Trivia QA: Jeopardy! quiz clues, in English, a greedy answer scored by word overlap with the show's answer. |
| `naturalqs_gen` | General QA: Natural Questions' real Google search queries, in English, a greedy answer scored by word overlap with the short answers. |
| `squad_gen` | General QA: SQuAD's crowdsourced questions on Wikipedia passages, in English, a greedy answer scored by word overlap. |
| `coqa_gen` | Conversation QA: CoQA's questions in a conversation about a passage, in English, a greedy answer scored by word overlap. |
| `minerva_math_algebra_gen` | Math: MATH's competition problems in algebra, in English, with sampled solutions graded on their final answer as in Minerva. |
| `minerva_math_counting_and_probability_gen` | Math: MATH's competition problems in counting and probability, in English, with sampled solutions graded on their final answer as in Minerva. |
| `minerva_math_geometry_gen` | Math: MATH's competition problems in geometry, in English, with sampled solutions graded on their final answer as in Minerva. |
| `minerva_math_intermediate_algebra_gen` | Math: MATH's competition problems in intermediate algebra, in English, with sampled solutions graded on their final answer as in Minerva. |
| `minerva_math_number_theory_gen` | Math: MATH's competition problems in number theory, in English, with sampled solutions graded on their final answer as in Minerva. |
| `minerva_math_prealgebra_gen` | Math: MATH's competition problems in prealgebra, in English, with sampled solutions graded on their final answer as in Minerva. |
| `minerva_math_precalculus_gen` | Math: MATH's competition problems in precalculus, in English, with sampled solutions graded on their final answer as in Minerva. |
| `bbh_boolean_expressions` | Reasoning: BIG-Bench Hard's boolean expressions task, in English, graded on the answer a sampled chain of thought reaches. |
| `bbh_causal_judgement` | Reasoning: BIG-Bench Hard's causal judgement task, in English, graded on the answer a sampled chain of thought reaches. |
| `bbh_date_understanding` | Reasoning: BIG-Bench Hard's date understanding task, in English, graded on the answer a sampled chain of thought reaches. |
| `bbh_disambiguation_qa` | Reasoning: BIG-Bench Hard's disambiguation qa task, in English, graded on the answer a sampled chain of thought reaches. |
| `bbh_dyck_languages` | Reasoning: BIG-Bench Hard's dyck languages task, in English, graded on the answer a sampled chain of thought reaches. |
| `bbh_formal_fallacies` | Reasoning: BIG-Bench Hard's formal fallacies task, in English, graded on the answer a sampled chain of thought reaches. |
| `bbh_geometric_shapes` | Reasoning: BIG-Bench Hard's geometric shapes task, in English, graded on the answer a sampled chain of thought reaches. |
| `bbh_hyperbaton` | Reasoning: BIG-Bench Hard's hyperbaton task, in English, graded on the answer a sampled chain of thought reaches. |
| `bbh_logical_deduction_five_objects` | Reasoning: BIG-Bench Hard's logical deduction five objects task, in English, graded on the answer a sampled chain of thought reaches. |
| `bbh_logical_deduction_seven_objects` | Reasoning: BIG-Bench Hard's logical deduction seven objects task, in English, graded on the answer a sampled chain of thought reaches. |
| `bbh_logical_deduction_three_objects` | Reasoning: BIG-Bench Hard's logical deduction three objects task, in English, graded on the answer a sampled chain of thought reaches. |
| `bbh_movie_recommendation` | Reasoning: BIG-Bench Hard's movie recommendation task, in English, graded on the answer a sampled chain of thought reaches. |
| `bbh_multistep_arithmetic_two` | Reasoning: BIG-Bench Hard's multistep arithmetic two task, in English, graded on the answer a sampled chain of thought reaches. |
| `bbh_navigate` | Reasoning: BIG-Bench Hard's navigate task, in English, graded on the answer a sampled chain of thought reaches. |
| `bbh_object_counting` | Reasoning: BIG-Bench Hard's object counting task, in English, graded on the answer a sampled chain of thought reaches. |
| `bbh_penguins_in_a_table` | Reasoning: BIG-Bench Hard's penguins in a table task, in English, graded on the answer a sampled chain of thought reaches. |
| `bbh_reasoning_about_colored_objects` | Reasoning: BIG-Bench Hard's reasoning about colored objects task, in English, graded on the answer a sampled chain of thought reaches. |
| `bbh_ruin_names` | Reasoning: BIG-Bench Hard's ruin names task, in English, graded on the answer a sampled chain of thought reaches. |
| `bbh_salient_translation_error_detection` | Reasoning: BIG-Bench Hard's salient translation error detection task, in English, graded on the answer a sampled chain of thought reaches. |
| `bbh_snarks` | Reasoning: BIG-Bench Hard's snarks task, in English, graded on the answer a sampled chain of thought reaches. |
| `bbh_sports_understanding` | Reasoning: BIG-Bench Hard's sports understanding task, in English, graded on the answer a sampled chain of thought reaches. |
| `bbh_temporal_sequences` | Reasoning: BIG-Bench Hard's temporal sequences task, in English, graded on the answer a sampled chain of thought reaches. |
| `bbh_tracking_shuffled_objects_five_objects` | Reasoning: BIG-Bench Hard's tracking shuffled objects five objects task, in English, graded on the answer a sampled chain of thought reaches. |
| `bbh_tracking_shuffled_objects_seven_objects` | Reasoning: BIG-Bench Hard's tracking shuffled objects seven objects task, in English, graded on the answer a sampled chain of thought reaches. |
| `bbh_tracking_shuffled_objects_three_objects` | Reasoning: BIG-Bench Hard's tracking shuffled objects three objects task, in English, graded on the answer a sampled chain of thought reaches. |
| `bbh_web_of_lies` | Reasoning: BIG-Bench Hard's web of lies task, in English, graded on the answer a sampled chain of thought reaches. |
| `bbh_word_sorting` | Reasoning: BIG-Bench Hard's word sorting task, in English, graded on the answer a sampled chain of thought reaches. |
| `mmlu_pro_math` | QA: MMLU-Pro's harder, reasoning-focused exam questions in the math category, in English, as multiple choice by option letter. |
| `mmlu_pro_health` | QA: MMLU-Pro's harder, reasoning-focused exam questions in the health category, in English, as multiple choice by option letter. |
| `mmlu_pro_physics` | QA: MMLU-Pro's harder, reasoning-focused exam questions in the physics category, in English, as multiple choice by option letter. |
| `mmlu_pro_business` | QA: MMLU-Pro's harder, reasoning-focused exam questions in the business category, in English, as multiple choice by option letter. |
| `mmlu_pro_biology` | QA: MMLU-Pro's harder, reasoning-focused exam questions in the biology category, in English, as multiple choice by option letter. |
| `mmlu_pro_chemistry` | QA: MMLU-Pro's harder, reasoning-focused exam questions in the chemistry category, in English, as multiple choice by option letter. |
| `mmlu_pro_computer_science` | QA: MMLU-Pro's harder, reasoning-focused exam questions in the computer science category, in English, as multiple choice by option letter. |
| `mmlu_pro_economics` | QA: MMLU-Pro's harder, reasoning-focused exam questions in the economics category, in English, as multiple choice by option letter. |
| `mmlu_pro_engineering` | QA: MMLU-Pro's harder, reasoning-focused exam questions in the engineering category, in English, as multiple choice by option letter. |
| `mmlu_pro_philosophy` | QA: MMLU-Pro's harder, reasoning-focused exam questions in the philosophy category, in English, as multiple choice by option letter. |
| `mmlu_pro_other` | QA: MMLU-Pro's harder, reasoning-focused exam questions in the other category, in English, as multiple choice by option letter. |
| `mmlu_pro_history` | QA: MMLU-Pro's harder, reasoning-focused exam questions in the history category, in English, as multiple choice by option letter. |
| `mmlu_pro_psychology` | QA: MMLU-Pro's harder, reasoning-focused exam questions in the psychology category, in English, as multiple choice by option letter. |
| `mmlu_pro_law` | QA: MMLU-Pro's harder, reasoning-focused exam questions in the law category, in English, as multiple choice by option letter. |
| `deepmind_math_algebra__linear_1d` | Math: DeepMind Mathematics' algebra__linear_1d questions, in English, graded on a sampled answer. |
| `deepmind_math_algebra__linear_1d_composed` | Math: DeepMind Mathematics' algebra__linear_1d_composed questions, in English, graded on a sampled answer. |
| `deepmind_math_algebra__linear_2d` | Math: DeepMind Mathematics' algebra__linear_2d questions, in English, graded on a sampled answer. |
| `deepmind_math_algebra__linear_2d_composed` | Math: DeepMind Mathematics' algebra__linear_2d_composed questions, in English, graded on a sampled answer. |
| `deepmind_math_algebra__polynomial_roots` | Math: DeepMind Mathematics' algebra__polynomial_roots questions, in English, graded on a sampled answer. |
| `deepmind_math_algebra__polynomial_roots_composed` | Math: DeepMind Mathematics' algebra__polynomial_roots_composed questions, in English, graded on a sampled answer. |
| `deepmind_math_algebra__sequence_next_term` | Math: DeepMind Mathematics' algebra__sequence_next_term questions, in English, graded on a sampled answer. |
| `deepmind_math_algebra__sequence_nth_term` | Math: DeepMind Mathematics' algebra__sequence_nth_term questions, in English, graded on a sampled answer. |
| `deepmind_math_arithmetic__add_or_sub` | Math: DeepMind Mathematics' arithmetic__add_or_sub questions, in English, graded on a sampled answer. |
| `deepmind_math_arithmetic__add_or_sub_in_base` | Math: DeepMind Mathematics' arithmetic__add_or_sub_in_base questions, in English, graded on a sampled answer. |
| `deepmind_math_arithmetic__add_sub_multiple` | Math: DeepMind Mathematics' arithmetic__add_sub_multiple questions, in English, graded on a sampled answer. |
| `deepmind_math_arithmetic__div` | Math: DeepMind Mathematics' arithmetic__div questions, in English, graded on a sampled answer. |
| `deepmind_math_arithmetic__mixed` | Math: DeepMind Mathematics' arithmetic__mixed questions, in English, graded on a sampled answer. |
| `deepmind_math_arithmetic__mul` | Math: DeepMind Mathematics' arithmetic__mul questions, in English, graded on a sampled answer. |
| `deepmind_math_arithmetic__mul_div_multiple` | Math: DeepMind Mathematics' arithmetic__mul_div_multiple questions, in English, graded on a sampled answer. |
| `deepmind_math_arithmetic__nearest_integer_root` | Math: DeepMind Mathematics' arithmetic__nearest_integer_root questions, in English, graded on a sampled answer. |
| `deepmind_math_arithmetic__simplify_surd` | Math: DeepMind Mathematics' arithmetic__simplify_surd questions, in English, graded on a sampled answer. |
| `deepmind_math_calculus__differentiate` | Math: DeepMind Mathematics' calculus__differentiate questions, in English, graded on a sampled answer. |
| `deepmind_math_calculus__differentiate_composed` | Math: DeepMind Mathematics' calculus__differentiate_composed questions, in English, graded on a sampled answer. |
| `deepmind_math_comparison__closest` | Math: DeepMind Mathematics' comparison__closest questions, in English, graded on a sampled answer. |
| `deepmind_math_comparison__closest_composed` | Math: DeepMind Mathematics' comparison__closest_composed questions, in English, graded on a sampled answer. |
| `deepmind_math_comparison__kth_biggest` | Math: DeepMind Mathematics' comparison__kth_biggest questions, in English, graded on a sampled answer. |
| `deepmind_math_comparison__kth_biggest_composed` | Math: DeepMind Mathematics' comparison__kth_biggest_composed questions, in English, graded on a sampled answer. |
| `deepmind_math_comparison__pair` | Math: DeepMind Mathematics' comparison__pair questions, in English, graded on a sampled answer. |
| `deepmind_math_comparison__pair_composed` | Math: DeepMind Mathematics' comparison__pair_composed questions, in English, graded on a sampled answer. |
| `deepmind_math_comparison__sort` | Math: DeepMind Mathematics' comparison__sort questions, in English, graded on a sampled answer. |
| `deepmind_math_comparison__sort_composed` | Math: DeepMind Mathematics' comparison__sort_composed questions, in English, graded on a sampled answer. |
| `deepmind_math_measurement__conversion` | Math: DeepMind Mathematics' measurement__conversion questions, in English, graded on a sampled answer. |
| `deepmind_math_measurement__time` | Math: DeepMind Mathematics' measurement__time questions, in English, graded on a sampled answer. |
| `deepmind_math_numbers__base_conversion` | Math: DeepMind Mathematics' numbers__base_conversion questions, in English, graded on a sampled answer. |
| `deepmind_math_numbers__div_remainder` | Math: DeepMind Mathematics' numbers__div_remainder questions, in English, graded on a sampled answer. |
| `deepmind_math_numbers__div_remainder_composed` | Math: DeepMind Mathematics' numbers__div_remainder_composed questions, in English, graded on a sampled answer. |
| `deepmind_math_numbers__gcd` | Math: DeepMind Mathematics' numbers__gcd questions, in English, graded on a sampled answer. |
| `deepmind_math_numbers__gcd_composed` | Math: DeepMind Mathematics' numbers__gcd_composed questions, in English, graded on a sampled answer. |
| `deepmind_math_numbers__is_factor` | Math: DeepMind Mathematics' numbers__is_factor questions, in English, graded on a sampled answer. |
| `deepmind_math_numbers__is_factor_composed` | Math: DeepMind Mathematics' numbers__is_factor_composed questions, in English, graded on a sampled answer. |
| `deepmind_math_numbers__is_prime` | Math: DeepMind Mathematics' numbers__is_prime questions, in English, graded on a sampled answer. |
| `deepmind_math_numbers__is_prime_composed` | Math: DeepMind Mathematics' numbers__is_prime_composed questions, in English, graded on a sampled answer. |
| `deepmind_math_numbers__lcm` | Math: DeepMind Mathematics' numbers__lcm questions, in English, graded on a sampled answer. |
| `deepmind_math_numbers__lcm_composed` | Math: DeepMind Mathematics' numbers__lcm_composed questions, in English, graded on a sampled answer. |
| `deepmind_math_numbers__list_prime_factors` | Math: DeepMind Mathematics' numbers__list_prime_factors questions, in English, graded on a sampled answer. |
| `deepmind_math_numbers__list_prime_factors_composed` | Math: DeepMind Mathematics' numbers__list_prime_factors_composed questions, in English, graded on a sampled answer. |
| `deepmind_math_numbers__place_value` | Math: DeepMind Mathematics' numbers__place_value questions, in English, graded on a sampled answer. |
| `deepmind_math_numbers__place_value_composed` | Math: DeepMind Mathematics' numbers__place_value_composed questions, in English, graded on a sampled answer. |
| `deepmind_math_numbers__round_number` | Math: DeepMind Mathematics' numbers__round_number questions, in English, graded on a sampled answer. |
| `deepmind_math_numbers__round_number_composed` | Math: DeepMind Mathematics' numbers__round_number_composed questions, in English, graded on a sampled answer. |
| `deepmind_math_polynomials__add` | Math: DeepMind Mathematics' polynomials__add questions, in English, graded on a sampled answer. |
| `deepmind_math_polynomials__coefficient_named` | Math: DeepMind Mathematics' polynomials__coefficient_named questions, in English, graded on a sampled answer. |
| `deepmind_math_polynomials__collect` | Math: DeepMind Mathematics' polynomials__collect questions, in English, graded on a sampled answer. |
| `deepmind_math_polynomials__compose` | Math: DeepMind Mathematics' polynomials__compose questions, in English, graded on a sampled answer. |
| `deepmind_math_polynomials__evaluate` | Math: DeepMind Mathematics' polynomials__evaluate questions, in English, graded on a sampled answer. |
| `deepmind_math_polynomials__evaluate_composed` | Math: DeepMind Mathematics' polynomials__evaluate_composed questions, in English, graded on a sampled answer. |
| `deepmind_math_polynomials__expand` | Math: DeepMind Mathematics' polynomials__expand questions, in English, graded on a sampled answer. |
| `deepmind_math_polynomials__simplify_power` | Math: DeepMind Mathematics' polynomials__simplify_power questions, in English, graded on a sampled answer. |
| `deepmind_math_probability__swr_p_level_set` | Math: DeepMind Mathematics' probability__swr_p_level_set questions, in English, graded on a sampled answer. |
| `deepmind_math_probability__swr_p_sequence` | Math: DeepMind Mathematics' probability__swr_p_sequence questions, in English, graded on a sampled answer. |
| `lbpp` | Code: LBPP's Python problems, harder than MBPP's, with English instructions, graded by running sampled programs against their tests. |
| `cap_chinese` | Real 會考 papers, Taiwan's junior-high exit exam: 國文 questions, in Traditional Chinese, as multiple choice, held out and reported only. |
| `cap_english` | Real 會考 papers, Taiwan's junior-high exit exam: 英文 questions, in English, as multiple choice, held out and reported only. |
| `cap_math` | Real 會考 papers, Taiwan's junior-high exit exam: 數學 questions, in Traditional Chinese, as multiple choice, held out and reported only. |
| `cap_science` | Real 會考 papers, Taiwan's junior-high exit exam: 自然 questions, in Traditional Chinese, as multiple choice, held out and reported only. |
| `cap_social` | Real 會考 papers, Taiwan's junior-high exit exam: 社會 questions, in Traditional Chinese, as multiple choice, held out and reported only. |
| `gsat_english` | Real 學測 papers, Taiwan's General Scholastic Ability Test: 英文 questions, in English, as multiple choice, held out and reported only. |
| `gsat_social` | Real 學測 papers, Taiwan's General Scholastic Ability Test: 社會 questions, in Traditional Chinese, as multiple choice, held out and reported only. |
| `gsat_chinese` | Real 學測 papers, Taiwan's General Scholastic Ability Test: 國文 questions, in Traditional Chinese, as multiple choice, held out and reported only. |
| `gsat_science` | Real 學測 papers, Taiwan's General Scholastic Ability Test: 自然 questions, in Traditional Chinese, as multiple choice, held out and reported only. |
| `gsat_math` | Real 學測 papers, Taiwan's General Scholastic Ability Test: 數學 questions, in Traditional Chinese, as multiple choice, held out and reported only. |
| `civil_chinese` | Real 高考三級 and 普考 papers, Taiwan's civil-service exams: 國文 questions, in Traditional Chinese, as multiple choice, held out and reported only. |
| `civil_law_english` | Real 高考三級 and 普考 papers, Taiwan's civil-service exams: 法學知識與英文 questions, in Traditional Chinese, as multiple choice, held out and reported only. |
| `civil_administrative_law` | Real 高考三級 and 普考 papers, Taiwan's civil-service exams: 行政法 questions, in Traditional Chinese, as multiple choice, held out and reported only. |
| `civil_civil_criminal_law` | Real 高考三級 and 普考 papers, Taiwan's civil-service exams: 民法與刑法 questions, in Traditional Chinese, as multiple choice, held out and reported only. |
| `civil_taxation` | Real 高考三級 and 普考 papers, Taiwan's civil-service exams: 稅務 questions, in Traditional Chinese, as multiple choice, held out and reported only. |
| `civil_accounting` | Real 高考三級 and 普考 papers, Taiwan's civil-service exams: 會計學 questions, in Traditional Chinese, as multiple choice, held out and reported only. |
| `civil_economics` | Real 高考三級 and 普考 papers, Taiwan's civil-service exams: 經濟學 questions, in Traditional Chinese, as multiple choice, held out and reported only. |
| `civil_public_admin` | Real 高考三級 and 普考 papers, Taiwan's civil-service exams: 公共行政 questions, in Traditional Chinese, as multiple choice, held out and reported only. |
| `civil_computer` | Real 高考三級 and 普考 papers, Taiwan's civil-service exams: 資訊工程 questions, in Traditional Chinese, as multiple choice, held out and reported only. |
| `civil_animal_physiology` | Real 高考三級 and 普考 papers, Taiwan's civil-service exams: 動物解剖生理學 questions, in Traditional Chinese, as multiple choice, held out and reported only. |
| `belebele_zho_hant` | Belebele: Traditional Chinese reading comprehension, questions on FLORES passages, as multiple choice. |
| `ceval_advanced_mathematics` | C-Eval's Simplified Chinese exam questions on 高等数学, as multiple choice. |
| `ceval_college_chemistry` | C-Eval's Simplified Chinese exam questions on 大学化学, as multiple choice. |
| `ceval_college_physics` | C-Eval's Simplified Chinese exam questions on 大学物理, as multiple choice. |
| `ceval_college_programming` | C-Eval's Simplified Chinese exam questions on 大学编程, as multiple choice. |
| `ceval_computer_architecture` | C-Eval's Simplified Chinese exam questions on 计算机组成, as multiple choice. |
| `ceval_computer_network` | C-Eval's Simplified Chinese exam questions on 计算机网络, as multiple choice. |
| `ceval_discrete_mathematics` | C-Eval's Simplified Chinese exam questions on 离散数学, as multiple choice. |
| `ceval_electrical_engineer` | C-Eval's Simplified Chinese exam questions on 注册电气工程师, as multiple choice. |
| `ceval_high_school_biology` | C-Eval's Simplified Chinese exam questions on 高中生物, as multiple choice. |
| `ceval_high_school_chemistry` | C-Eval's Simplified Chinese exam questions on 高中化学, as multiple choice. |
| `ceval_high_school_mathematics` | C-Eval's Simplified Chinese exam questions on 高中数学, as multiple choice. |
| `ceval_high_school_physics` | C-Eval's Simplified Chinese exam questions on 高中物理, as multiple choice. |
| `ceval_metrology_engineer` | C-Eval's Simplified Chinese exam questions on 注册计量师, as multiple choice. |
| `ceval_middle_school_biology` | C-Eval's Simplified Chinese exam questions on 初中生物, as multiple choice. |
| `ceval_middle_school_chemistry` | C-Eval's Simplified Chinese exam questions on 初中化学, as multiple choice. |
| `ceval_middle_school_mathematics` | C-Eval's Simplified Chinese exam questions on 初中数学, as multiple choice. |
| `ceval_middle_school_physics` | C-Eval's Simplified Chinese exam questions on 初中物理, as multiple choice. |
| `ceval_operating_system` | C-Eval's Simplified Chinese exam questions on 操作系统, as multiple choice. |
| `ceval_probability_and_statistics` | C-Eval's Simplified Chinese exam questions on 概率统计, as multiple choice. |
| `ceval_veterinary_medicine` | C-Eval's Simplified Chinese exam questions on 兽医学, as multiple choice. |
| `ceval_business_administration` | C-Eval's Simplified Chinese exam questions on 工商管理, as multiple choice. |
| `ceval_college_economics` | C-Eval's Simplified Chinese exam questions on 大学经济学, as multiple choice. |
| `ceval_education_science` | C-Eval's Simplified Chinese exam questions on 教育学, as multiple choice. |
| `ceval_high_school_geography` | C-Eval's Simplified Chinese exam questions on 高中地理, as multiple choice. |
| `ceval_high_school_politics` | C-Eval's Simplified Chinese exam questions on 高中政治, as multiple choice. |
| `ceval_mao_zedong_thought` | C-Eval's Simplified Chinese exam questions on 毛泽东思想和中国特色社会主义理论体系概论, as multiple choice. |
| `ceval_marxism` | C-Eval's Simplified Chinese exam questions on 马克思主义基本原理, as multiple choice. |
| `ceval_middle_school_geography` | C-Eval's Simplified Chinese exam questions on 初中地理, as multiple choice. |
| `ceval_middle_school_politics` | C-Eval's Simplified Chinese exam questions on 初中政治, as multiple choice. |
| `ceval_teacher_qualification` | C-Eval's Simplified Chinese exam questions on 教师资格, as multiple choice. |
| `ceval_art_studies` | C-Eval's Simplified Chinese exam questions on 艺术学, as multiple choice. |
| `ceval_chinese_language_and_literature` | C-Eval's Simplified Chinese exam questions on 中国语言文学, as multiple choice. |
| `ceval_high_school_chinese` | C-Eval's Simplified Chinese exam questions on 高中语文, as multiple choice. |
| `ceval_high_school_history` | C-Eval's Simplified Chinese exam questions on 高中历史, as multiple choice. |
| `ceval_ideological_and_moral_cultivation` | C-Eval's Simplified Chinese exam questions on 思想道德修养与法律基础, as multiple choice. |
| `ceval_law` | C-Eval's Simplified Chinese exam questions on 法学, as multiple choice. |
| `ceval_legal_professional` | C-Eval's Simplified Chinese exam questions on 法律职业资格, as multiple choice. |
| `ceval_logic` | C-Eval's Simplified Chinese exam questions on 逻辑学, as multiple choice. |
| `ceval_middle_school_history` | C-Eval's Simplified Chinese exam questions on 初中历史, as multiple choice. |
| `ceval_modern_chinese_history` | C-Eval's Simplified Chinese exam questions on 近代史纲要, as multiple choice. |
| `ceval_professional_tour_guide` | C-Eval's Simplified Chinese exam questions on 导游资格, as multiple choice. |
| `ceval_accountant` | C-Eval's Simplified Chinese exam questions on 注册会计师, as multiple choice. |
| `ceval_basic_medicine` | C-Eval's Simplified Chinese exam questions on 基础医学, as multiple choice. |
| `ceval_civil_servant` | C-Eval's Simplified Chinese exam questions on 公务员, as multiple choice. |
| `ceval_clinical_medicine` | C-Eval's Simplified Chinese exam questions on 临床医学, as multiple choice. |
| `ceval_environmental_impact_assessment_engineer` | C-Eval's Simplified Chinese exam questions on 环境影响评价工程师, as multiple choice. |
| `ceval_fire_engineer` | C-Eval's Simplified Chinese exam questions on 注册消防工程师, as multiple choice. |
| `ceval_physician` | C-Eval's Simplified Chinese exam questions on 医师资格, as multiple choice. |
| `ceval_plant_protection` | C-Eval's Simplified Chinese exam questions on 植物保护, as multiple choice. |
| `ceval_sports_science` | C-Eval's Simplified Chinese exam questions on 体育学, as multiple choice. |
| `ceval_tax_accountant` | C-Eval's Simplified Chinese exam questions on 税务师, as multiple choice. |
| `ceval_urban_and_rural_planner` | C-Eval's Simplified Chinese exam questions on 注册城乡规划师, as multiple choice. |
| `cmmlu_anatomy` | CMMLU's Simplified Chinese exam questions on 解剖学, as multiple choice. |
| `cmmlu_astronomy` | CMMLU's Simplified Chinese exam questions on 天文学, as multiple choice. |
| `cmmlu_college_actuarial_science` | CMMLU's Simplified Chinese exam questions on 大学精算学, as multiple choice. |
| `cmmlu_college_engineering_hydrology` | CMMLU's Simplified Chinese exam questions on 大学工程水文学, as multiple choice. |
| `cmmlu_college_mathematics` | CMMLU's Simplified Chinese exam questions on 大学数学, as multiple choice. |
| `cmmlu_college_medical_statistics` | CMMLU's Simplified Chinese exam questions on 大学医学统计, as multiple choice. |
| `cmmlu_computer_science` | CMMLU's Simplified Chinese exam questions on 计算机科学, as multiple choice. |
| `cmmlu_conceptual_physics` | CMMLU's Simplified Chinese exam questions on 概念物理学, as multiple choice. |
| `cmmlu_electrical_engineering` | CMMLU's Simplified Chinese exam questions on 电气工程, as multiple choice. |
| `cmmlu_elementary_mathematics` | CMMLU's Simplified Chinese exam questions on 初等数学, as multiple choice. |
| `cmmlu_genetics` | CMMLU's Simplified Chinese exam questions on 遗传学, as multiple choice. |
| `cmmlu_high_school_biology` | CMMLU's Simplified Chinese exam questions on 高中生物, as multiple choice. |
| `cmmlu_high_school_chemistry` | CMMLU's Simplified Chinese exam questions on 高中化学, as multiple choice. |
| `cmmlu_high_school_mathematics` | CMMLU's Simplified Chinese exam questions on 高中数学, as multiple choice. |
| `cmmlu_high_school_physics` | CMMLU's Simplified Chinese exam questions on 高中物理学, as multiple choice. |
| `cmmlu_machine_learning` | CMMLU's Simplified Chinese exam questions on 机器学习, as multiple choice. |
| `cmmlu_virology` | CMMLU's Simplified Chinese exam questions on 病毒学, as multiple choice. |
| `cmmlu_ancient_chinese` | CMMLU's Simplified Chinese exam questions on 古汉语, as multiple choice. |
| `cmmlu_business_ethics` | CMMLU's Simplified Chinese exam questions on 商业伦理, as multiple choice. |
| `cmmlu_chinese_civil_service_exam` | CMMLU's Simplified Chinese exam questions on 中国公务员考试, as multiple choice. |
| `cmmlu_chinese_food_culture` | CMMLU's Simplified Chinese exam questions on 中国饮食文化, as multiple choice. |
| `cmmlu_chinese_foreign_policy` | CMMLU's Simplified Chinese exam questions on 中国外交政策, as multiple choice. |
| `cmmlu_chinese_teacher_qualification` | CMMLU's Simplified Chinese exam questions on 中国教师资格, as multiple choice. |
| `cmmlu_college_education` | CMMLU's Simplified Chinese exam questions on 大学教育学, as multiple choice. |
| `cmmlu_economics` | CMMLU's Simplified Chinese exam questions on 经济学, as multiple choice. |
| `cmmlu_education` | CMMLU's Simplified Chinese exam questions on 教育学, as multiple choice. |
| `cmmlu_elementary_chinese` | CMMLU's Simplified Chinese exam questions on 小学语文, as multiple choice. |
| `cmmlu_ethnology` | CMMLU's Simplified Chinese exam questions on 民族学, as multiple choice. |
| `cmmlu_high_school_geography` | CMMLU's Simplified Chinese exam questions on 高中地理, as multiple choice. |
| `cmmlu_high_school_politics` | CMMLU's Simplified Chinese exam questions on 高中政治, as multiple choice. |
| `cmmlu_journalism` | CMMLU's Simplified Chinese exam questions on 新闻学, as multiple choice. |
| `cmmlu_management` | CMMLU's Simplified Chinese exam questions on 管理学, as multiple choice. |
| `cmmlu_marketing` | CMMLU's Simplified Chinese exam questions on 市场营销, as multiple choice. |
| `cmmlu_modern_chinese` | CMMLU's Simplified Chinese exam questions on 现代汉语, as multiple choice. |
| `cmmlu_professional_accounting` | CMMLU's Simplified Chinese exam questions on 专业会计, as multiple choice. |
| `cmmlu_professional_psychology` | CMMLU's Simplified Chinese exam questions on 专业心理学, as multiple choice. |
| `cmmlu_public_relations` | CMMLU's Simplified Chinese exam questions on 公共关系, as multiple choice. |
| `cmmlu_security_study` | CMMLU's Simplified Chinese exam questions on 安全研究, as multiple choice. |
| `cmmlu_sociology` | CMMLU's Simplified Chinese exam questions on 社会学, as multiple choice. |
| `cmmlu_arts` | CMMLU's Simplified Chinese exam questions on 艺术学, as multiple choice. |
| `cmmlu_chinese_history` | CMMLU's Simplified Chinese exam questions on 中国历史, as multiple choice. |
| `cmmlu_chinese_literature` | CMMLU's Simplified Chinese exam questions on 中国文学, as multiple choice. |
| `cmmlu_college_law` | CMMLU's Simplified Chinese exam questions on 大学法律, as multiple choice. |
| `cmmlu_global_facts` | CMMLU's Simplified Chinese exam questions on 全球事实, as multiple choice. |
| `cmmlu_international_law` | CMMLU's Simplified Chinese exam questions on 国际法学, as multiple choice. |
| `cmmlu_jurisprudence` | CMMLU's Simplified Chinese exam questions on 法理学, as multiple choice. |
| `cmmlu_logical` | CMMLU's Simplified Chinese exam questions on 逻辑学, as multiple choice. |
| `cmmlu_marxist_theory` | CMMLU's Simplified Chinese exam questions on 马克思主义理论, as multiple choice. |
| `cmmlu_philosophy` | CMMLU's Simplified Chinese exam questions on 哲学, as multiple choice. |
| `cmmlu_professional_law` | CMMLU's Simplified Chinese exam questions on 专业法学, as multiple choice. |
| `cmmlu_world_history` | CMMLU's Simplified Chinese exam questions on 世界历史, as multiple choice. |
| `cmmlu_world_religions` | CMMLU's Simplified Chinese exam questions on 世界宗教, as multiple choice. |
| `cmmlu_agronomy` | CMMLU's Simplified Chinese exam questions on 农学, as multiple choice. |
| `cmmlu_chinese_driving_rule` | CMMLU's Simplified Chinese exam questions on 中国驾驶规则, as multiple choice. |
| `cmmlu_clinical_knowledge` | CMMLU's Simplified Chinese exam questions on 临床知识, as multiple choice. |
| `cmmlu_college_medicine` | CMMLU's Simplified Chinese exam questions on 大学医学, as multiple choice. |
| `cmmlu_computer_security` | CMMLU's Simplified Chinese exam questions on 计算机安全, as multiple choice. |
| `cmmlu_construction_project_management` | CMMLU's Simplified Chinese exam questions on 建设工程管理, as multiple choice. |
| `cmmlu_elementary_commonsense` | CMMLU's Simplified Chinese exam questions on 小学常识, as multiple choice. |
| `cmmlu_elementary_information_and_technology` | CMMLU's Simplified Chinese exam questions on 小学信息技术, as multiple choice. |
| `cmmlu_food_science` | CMMLU's Simplified Chinese exam questions on 食品科学, as multiple choice. |
| `cmmlu_human_sexuality` | CMMLU's Simplified Chinese exam questions on 人类性行为, as multiple choice. |
| `cmmlu_legal_and_moral_basis` | CMMLU's Simplified Chinese exam questions on 法律与道德基础, as multiple choice. |
| `cmmlu_nutrition` | CMMLU's Simplified Chinese exam questions on 营养学, as multiple choice. |
| `cmmlu_professional_medicine` | CMMLU's Simplified Chinese exam questions on 专业医学, as multiple choice. |
| `cmmlu_sports_science` | CMMLU's Simplified Chinese exam questions on 体育学, as multiple choice. |
| `cmmlu_traditional_chinese_medicine` | CMMLU's Simplified Chinese exam questions on 中医中药, as multiple choice. |
| `paloma_c4_en` | Paloma's C4: Common Crawl pages filtered to natural English, read by bits per byte of whole documents. |
| `paloma_mc4` | Paloma's mC4: the English part of a multilingual Common Crawl corpus, read by bits per byte of whole documents. |
| `paloma_wikitext_103` | Paloma's WikiText-103: English Wikipedia articles, a classic perplexity benchmark, read by bits per byte of whole documents. |
| `paloma_ptb` | Paloma's Penn Treebank: pretokenized Wall Street Journal articles, in English, read by bits per byte of whole documents. |
| `paloma_falcon-refinedweb` | Paloma's Falcon RefinedWeb: English Common Crawl text under interpretable filters, read by bits per byte of whole documents. |
| `paloma_dolma-v1_5__common-crawl` | Paloma's Dolma: web, academic, Reddit, code and Wikipedia text held out of OLMo's training corpus, read by bits per byte: the domain common-crawl. |
| `paloma_dolma-v1_5__pes2o` | Paloma's Dolma: web, academic, Reddit, code and Wikipedia text held out of OLMo's training corpus, read by bits per byte: the domain pes2o. |
| `paloma_dolma-v1_5__reddit_uniform` | Paloma's Dolma: web, academic, Reddit, code and Wikipedia text held out of OLMo's training corpus, read by bits per byte: the domain reddit_uniform. |
| `paloma_dolma-v1_5__stack_uniform` | Paloma's Dolma: web, academic, Reddit, code and Wikipedia text held out of OLMo's training corpus, read by bits per byte: the domain stack_uniform. |
| `paloma_dolma-v1_5__wiki` | Paloma's Dolma: web, academic, Reddit, code and Wikipedia text held out of OLMo's training corpus, read by bits per byte: the domain wiki. |
| `paloma_c4_100_domains__1_www.nytimes.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 1_www.nytimes.com. |
| `paloma_c4_100_domains__2_en.wikipedia.org` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 2_en.wikipedia.org. |
| `paloma_c4_100_domains__4_www.latimes.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 4_www.latimes.com. |
| `paloma_c4_100_domains__5_www.theguardian.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 5_www.theguardian.com. |
| `paloma_c4_100_domains__6_www.huffpost.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 6_www.huffpost.com. |
| `paloma_c4_100_domains__7_patents.google.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 7_patents.google.com. |
| `paloma_c4_100_domains__8_www.businessinsider.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 8_www.businessinsider.com. |
| `paloma_c4_100_domains__9_www.forbes.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 9_www.forbes.com. |
| `paloma_c4_100_domains__10_www.eventbrite.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 10_www.eventbrite.com. |
| `paloma_c4_100_domains__11_link.springer.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 11_link.springer.com. |
| `paloma_c4_100_domains__12_www.chicagotribune.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 12_www.chicagotribune.com. |
| `paloma_c4_100_domains__13_www.foxnews.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 13_www.foxnews.com. |
| `paloma_c4_100_domains__14_www.aljazeera.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 14_www.aljazeera.com. |
| `paloma_c4_100_domains__15_www.dailymail.co.uk` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 15_www.dailymail.co.uk. |
| `paloma_c4_100_domains__16_www.ncbi.nlm.nih.gov` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 16_www.ncbi.nlm.nih.gov. |
| `paloma_c4_100_domains__17_www.express.co.uk` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 17_www.express.co.uk. |
| `paloma_c4_100_domains__18_en.m.wikipedia.org` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 18_en.m.wikipedia.org. |
| `paloma_c4_100_domains__19_www.cnet.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 19_www.cnet.com. |
| `paloma_c4_100_domains__20_www.telegraph.co.uk` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 20_www.telegraph.co.uk. |
| `paloma_c4_100_domains__21_www.theatlantic.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 21_www.theatlantic.com. |
| `paloma_c4_100_domains__22_forums.macrumors.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 22_forums.macrumors.com. |
| `paloma_c4_100_domains__23_www.oreilly.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 23_www.oreilly.com. |
| `paloma_c4_100_domains__24_www.washingtonpost.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 24_www.washingtonpost.com. |
| `paloma_c4_100_domains__25_www.zdnet.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 25_www.zdnet.com. |
| `paloma_c4_100_domains__26_www.foxbusiness.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 26_www.foxbusiness.com. |
| `paloma_c4_100_domains__27_www.reuters.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 27_www.reuters.com. |
| `paloma_c4_100_domains__28_www.ibtimes.co.uk` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 28_www.ibtimes.co.uk. |
| `paloma_c4_100_domains__29_www.rt.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 29_www.rt.com. |
| `paloma_c4_100_domains__30_www.prweb.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 30_www.prweb.com. |
| `paloma_c4_100_domains__31_www.deviantart.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 31_www.deviantart.com. |
| `paloma_c4_100_domains__32_www.si.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 32_www.si.com. |
| `paloma_c4_100_domains__33_www.bbc.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 33_www.bbc.com. |
| `paloma_c4_100_domains__34_github.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 34_github.com. |
| `paloma_c4_100_domains__35_nypost.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 35_nypost.com. |
| `paloma_c4_100_domains__36_itunes.apple.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 36_itunes.apple.com. |
| `paloma_c4_100_domains__37_www.instructables.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 37_www.instructables.com. |
| `paloma_c4_100_domains__38_www.youtube.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 38_www.youtube.com. |
| `paloma_c4_100_domains__39_www.booking.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 39_www.booking.com. |
| `paloma_c4_100_domains__40_www.etsy.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 40_www.etsy.com. |
| `paloma_c4_100_domains__41_www.marketwired.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 41_www.marketwired.com. |
| `paloma_c4_100_domains__42_sites.google.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 42_sites.google.com. |
| `paloma_c4_100_domains__43_www.baltimoresun.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 43_www.baltimoresun.com. |
| `paloma_c4_100_domains__44_www.agreatertown.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 44_www.agreatertown.com. |
| `paloma_c4_100_domains__45_www.npr.org` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 45_www.npr.org. |
| `paloma_c4_100_domains__46_www.fool.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 46_www.fool.com. |
| `paloma_c4_100_domains__47_www.tripadvisor.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 47_www.tripadvisor.com. |
| `paloma_c4_100_domains__48_www.bbc.co.uk` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 48_www.bbc.co.uk. |
| `paloma_c4_100_domains__49_lists.w3.org` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 49_lists.w3.org. |
| `paloma_c4_100_domains__50_mashable.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 50_mashable.com. |
| `paloma_c4_100_domains__51_disneyparksmomspanel.disney.go.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 51_disneyparksmomspanel.disney.go.com. |
| `paloma_c4_100_domains__52_www.cnbc.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 52_www.cnbc.com. |
| `paloma_c4_100_domains__53_answers.sap.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 53_answers.sap.com. |
| `paloma_c4_100_domains__54_homestars.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 54_homestars.com. |
| `paloma_c4_100_domains__55_www.hindustantimes.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 55_www.hindustantimes.com. |
| `paloma_c4_100_domains__56_www.reference.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 56_www.reference.com. |
| `paloma_c4_100_domains__57_www.city-data.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 57_www.city-data.com. |
| `paloma_c4_100_domains__58_medium.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 58_medium.com. |
| `paloma_c4_100_domains__59_app-wiringdiagram.herokuapp.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 59_app-wiringdiagram.herokuapp.com. |
| `paloma_c4_100_domains__60_www.csmonitor.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 60_www.csmonitor.com. |
| `paloma_c4_100_domains__61_www.adweek.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 61_www.adweek.com. |
| `paloma_c4_100_domains__62_docs.microsoft.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 62_docs.microsoft.com. |
| `paloma_c4_100_domains__63_www.yahoo.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 63_www.yahoo.com. |
| `paloma_c4_100_domains__64_www.thesun.co.uk` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 64_www.thesun.co.uk. |
| `paloma_c4_100_domains__65_www.nydailynews.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 65_www.nydailynews.com. |
| `paloma_c4_100_domains__66_www.dailystar.co.uk` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 66_www.dailystar.co.uk. |
| `paloma_c4_100_domains__67_fineartamerica.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 67_fineartamerica.com. |
| `paloma_c4_100_domains__68_www.kickstarter.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 68_www.kickstarter.com. |
| `paloma_c4_100_domains__69_uk.reuters.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 69_uk.reuters.com. |
| `paloma_c4_100_domains__70_www.insiderpages.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 70_www.insiderpages.com. |
| `paloma_c4_100_domains__71_www.inquisitr.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 71_www.inquisitr.com. |
| `paloma_c4_100_domains__72_lists.debian.org` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 72_lists.debian.org. |
| `paloma_c4_100_domains__73_www.straitstimes.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 73_www.straitstimes.com. |
| `paloma_c4_100_domains__74_www.cbsnews.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 74_www.cbsnews.com. |
| `paloma_c4_100_domains__75_simple.wikipedia.org` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 75_simple.wikipedia.org. |
| `paloma_c4_100_domains__76_deadline.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 76_deadline.com. |
| `paloma_c4_100_domains__77_www.androidheadlines.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 77_www.androidheadlines.com. |
| `paloma_c4_100_domains__78_www.wired.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 78_www.wired.com. |
| `paloma_c4_100_domains__79_www.bustle.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 79_www.bustle.com. |
| `paloma_c4_100_domains__80_premium.wpmudev.org` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 80_premium.wpmudev.org. |
| `paloma_c4_100_domains__81_www.librarything.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 81_www.librarything.com. |
| `paloma_c4_100_domains__82_mail-archives.apache.org` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 82_mail-archives.apache.org. |
| `paloma_c4_100_domains__83_scholars.duke.edu` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 83_scholars.duke.edu. |
| `paloma_c4_100_domains__84_www.glassdoor.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 84_www.glassdoor.com. |
| `paloma_c4_100_domains__85_www.pcworld.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 85_www.pcworld.com. |
| `paloma_c4_100_domains__86_www.shutterstock.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 86_www.shutterstock.com. |
| `paloma_c4_100_domains__87_myemail.constantcontact.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 87_myemail.constantcontact.com. |
| `paloma_c4_100_domains__88_www.eventbrite.co.uk` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 88_www.eventbrite.co.uk. |
| `paloma_c4_100_domains__89_www.fastcompany.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 89_www.fastcompany.com. |
| `paloma_c4_100_domains__90_www.firstpost.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 90_www.firstpost.com. |
| `paloma_c4_100_domains__91_www.entrepreneur.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 91_www.entrepreneur.com. |
| `paloma_c4_100_domains__92_www.breitbart.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 92_www.breitbart.com. |
| `paloma_c4_100_domains__93_techcrunch.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 93_techcrunch.com. |
| `paloma_c4_100_domains__94_www.nme.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 94_www.nme.com. |
| `paloma_c4_100_domains__95_www.ndtv.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 95_www.ndtv.com. |
| `paloma_c4_100_domains__96_finance.yahoo.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 96_finance.yahoo.com. |
| `paloma_c4_100_domains__97_archives.lib.state.ma.us` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 97_archives.lib.state.ma.us. |
| `paloma_c4_100_domains__98_www.gsmarena.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 98_www.gsmarena.com. |
| `paloma_c4_100_domains__99_www.lonelyplanet.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 99_www.lonelyplanet.com. |
| `paloma_c4_100_domains__100_www.ign.com` | Paloma's C4 websites: English pages from the sites with the most pages in C4, read by bits per byte: the domain 100_www.ign.com. |
| `paloma_dolma_100_subreddits__00_AskReddit` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 00_AskReddit. |
| `paloma_dolma_100_subreddits__01_politics` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 01_politics. |
| `paloma_dolma_100_subreddits__02_AmItheAsshole` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 02_AmItheAsshole. |
| `paloma_dolma_100_subreddits__03_worldnews` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 03_worldnews. |
| `paloma_dolma_100_subreddits__04_relationships` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 04_relationships. |
| `paloma_dolma_100_subreddits__05_relationship_advice` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 05_relationship_advice. |
| `paloma_dolma_100_subreddits__06_news` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 06_news. |
| `paloma_dolma_100_subreddits__07_leagueoflegends` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 07_leagueoflegends. |
| `paloma_dolma_100_subreddits__08_todayilearned` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 08_todayilearned. |
| `paloma_dolma_100_subreddits__09_TwoXChromosomes` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 09_TwoXChromosomes. |
| `paloma_dolma_100_subreddits__10_personalfinance` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 10_personalfinance. |
| `paloma_dolma_100_subreddits__11_changemyview` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 11_changemyview. |
| `paloma_dolma_100_subreddits__12_unpopularopinion` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 12_unpopularopinion. |
| `paloma_dolma_100_subreddits__13_movies` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 13_movies. |
| `paloma_dolma_100_subreddits__14_Games` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 14_Games. |
| `paloma_dolma_100_subreddits__15_nba` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 15_nba. |
| `paloma_dolma_100_subreddits__16_pics` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 16_pics. |
| `paloma_dolma_100_subreddits__17_gaming` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 17_gaming. |
| `paloma_dolma_100_subreddits__18_soccer` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 18_soccer. |
| `paloma_dolma_100_subreddits__19_nfl` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 19_nfl. |
| `paloma_dolma_100_subreddits__20_explainlikeimfive` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 20_explainlikeimfive. |
| `paloma_dolma_100_subreddits__21_conspiracy` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 21_conspiracy. |
| `paloma_dolma_100_subreddits__22_atheism` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 22_atheism. |
| `paloma_dolma_100_subreddits__23_AskMen` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 23_AskMen. |
| `paloma_dolma_100_subreddits__24_videos` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 24_videos. |
| `paloma_dolma_100_subreddits__25_sex` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 25_sex. |
| `paloma_dolma_100_subreddits__26_raisedbynarcissists` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 26_raisedbynarcissists. |
| `paloma_dolma_100_subreddits__27_NoStupidQuestions` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 27_NoStupidQuestions. |
| `paloma_dolma_100_subreddits__28_DestinyTheGame` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 28_DestinyTheGame. |
| `paloma_dolma_100_subreddits__29_anime` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 29_anime. |
| `paloma_dolma_100_subreddits__30_DnD` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 30_DnD. |
| `paloma_dolma_100_subreddits__31_ukpolitics` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 31_ukpolitics. |
| `paloma_dolma_100_subreddits__32_funny` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 32_funny. |
| `paloma_dolma_100_subreddits__33_europe` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 33_europe. |
| `paloma_dolma_100_subreddits__34_canada` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 34_canada. |
| `paloma_dolma_100_subreddits__35_Christianity` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 35_Christianity. |
| `paloma_dolma_100_subreddits__36_SquaredCircle` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 36_SquaredCircle. |
| `paloma_dolma_100_subreddits__37_AskWomen` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 37_AskWomen. |
| `paloma_dolma_100_subreddits__38_legaladvice` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 38_legaladvice. |
| `paloma_dolma_100_subreddits__39_JUSTNOMIL` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 39_JUSTNOMIL. |
| `paloma_dolma_100_subreddits__40_technology` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 40_technology. |
| `paloma_dolma_100_subreddits__41_IAmA` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 41_IAmA. |
| `paloma_dolma_100_subreddits__42_wow` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 42_wow. |
| `paloma_dolma_100_subreddits__43_Parenting` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 43_Parenting. |
| `paloma_dolma_100_subreddits__44_exmormon` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 44_exmormon. |
| `paloma_dolma_100_subreddits__45_AdviceAnimals` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 45_AdviceAnimals. |
| `paloma_dolma_100_subreddits__46_childfree` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 46_childfree. |
| `paloma_dolma_100_subreddits__47_unitedkingdom` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 47_unitedkingdom. |
| `paloma_dolma_100_subreddits__48_ffxiv` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 48_ffxiv. |
| `paloma_dolma_100_subreddits__49_dndnext` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 49_dndnext. |
| `paloma_dolma_100_subreddits__50_ADHD` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 50_ADHD. |
| `paloma_dolma_100_subreddits__51_loseit` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 51_loseit. |
| `paloma_dolma_100_subreddits__52_asoiaf` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 52_asoiaf. |
| `paloma_dolma_100_subreddits__53_BabyBumps` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 53_BabyBumps. |
| `paloma_dolma_100_subreddits__54_Advice` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 54_Advice. |
| `paloma_dolma_100_subreddits__55_australia` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 55_australia. |
| `paloma_dolma_100_subreddits__56_CFB` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 56_CFB. |
| `paloma_dolma_100_subreddits__57_offmychest` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 57_offmychest. |
| `paloma_dolma_100_subreddits__58_PublicFreakout` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 58_PublicFreakout. |
| `paloma_dolma_100_subreddits__59_TrueOffMyChest` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 59_TrueOffMyChest. |
| `paloma_dolma_100_subreddits__60_science` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 60_science. |
| `paloma_dolma_100_subreddits__61_magicTCG` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 61_magicTCG. |
| `paloma_dolma_100_subreddits__62_asktransgender` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 62_asktransgender. |
| `paloma_dolma_100_subreddits__63_DotA2` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 63_DotA2. |
| `paloma_dolma_100_subreddits__64_neoliberal` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 64_neoliberal. |
| `paloma_dolma_100_subreddits__65_whowouldwin` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 65_whowouldwin. |
| `paloma_dolma_100_subreddits__66_depression` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 66_depression. |
| `paloma_dolma_100_subreddits__67_WTF` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 67_WTF. |
| `paloma_dolma_100_subreddits__68_pathofexile` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 68_pathofexile. |
| `paloma_dolma_100_subreddits__69_PoliticalDiscussion` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 69_PoliticalDiscussion. |
| `paloma_dolma_100_subreddits__70_Libertarian` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 70_Libertarian. |
| `paloma_dolma_100_subreddits__71_PurplePillDebate` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 71_PurplePillDebate. |
| `paloma_dolma_100_subreddits__72_Fitness` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 72_Fitness. |
| `paloma_dolma_100_subreddits__73_books` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 73_books. |
| `paloma_dolma_100_subreddits__74_dogs` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 74_dogs. |
| `paloma_dolma_100_subreddits__75_pcmasterrace` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 75_pcmasterrace. |
| `paloma_dolma_100_subreddits__76_teenagers` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 76_teenagers. |
| `paloma_dolma_100_subreddits__77_stopdrinking` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 77_stopdrinking. |
| `paloma_dolma_100_subreddits__78_Overwatch` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 78_Overwatch. |
| `paloma_dolma_100_subreddits__79_television` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 79_television. |
| `paloma_dolma_100_subreddits__80_buildapc` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 80_buildapc. |
| `paloma_dolma_100_subreddits__81_askscience` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 81_askscience. |
| `paloma_dolma_100_subreddits__82_programming` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 82_programming. |
| `paloma_dolma_100_subreddits__83_Guildwars2` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 83_Guildwars2. |
| `paloma_dolma_100_subreddits__84_cars` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 84_cars. |
| `paloma_dolma_100_subreddits__85_formula1` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 85_formula1. |
| `paloma_dolma_100_subreddits__86_sysadmin` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 86_sysadmin. |
| `paloma_dolma_100_subreddits__87_hockey` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 87_hockey. |
| `paloma_dolma_100_subreddits__88_india` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 88_india. |
| `paloma_dolma_100_subreddits__89_SubredditDrama` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 89_SubredditDrama. |
| `paloma_dolma_100_subreddits__90_DMAcademy` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 90_DMAcademy. |
| `paloma_dolma_100_subreddits__91_dating_advice` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 91_dating_advice. |
| `paloma_dolma_100_subreddits__92_Catholicism` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 92_Catholicism. |
| `paloma_dolma_100_subreddits__93_Drugs` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 93_Drugs. |
| `paloma_dolma_100_subreddits__94_trees` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 94_trees. |
| `paloma_dolma_100_subreddits__95_boardgames` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 95_boardgames. |
| `paloma_dolma_100_subreddits__96_Conservative` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 96_Conservative. |
| `paloma_dolma_100_subreddits__97_Futurology` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 97_Futurology. |
| `paloma_dolma_100_subreddits__98_beyondthebump` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 98_beyondthebump. |
| `paloma_dolma_100_subreddits__99_weddingplanning` | Paloma's Dolma subreddits: posts held out of Dolma from its most active subreddits, in English, read by bits per byte: the domain 99_weddingplanning. |
| `paloma_dolma_100_programing_languages__00_text` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 00_text. |
| `paloma_dolma_100_programing_languages__01_markdown` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 01_markdown. |
| `paloma_dolma_100_programing_languages__02_c` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 02_c. |
| `paloma_dolma_100_programing_languages__03_php` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 03_php. |
| `paloma_dolma_100_programing_languages__04_java` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 04_java. |
| `paloma_dolma_100_programing_languages__05_c++` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 05_c++. |
| `paloma_dolma_100_programing_languages__06_python` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 06_python. |
| `paloma_dolma_100_programing_languages__07_javascript` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 07_javascript. |
| `paloma_dolma_100_programing_languages__08_html` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 08_html. |
| `paloma_dolma_100_programing_languages__09_c#` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 09_c#. |
| `paloma_dolma_100_programing_languages__10_yaml` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 10_yaml. |
| `paloma_dolma_100_programing_languages__11_go` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 11_go. |
| `paloma_dolma_100_programing_languages__12_typescript` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 12_typescript. |
| `paloma_dolma_100_programing_languages__13_xml` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 13_xml. |
| `paloma_dolma_100_programing_languages__14_css` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 14_css. |
| `paloma_dolma_100_programing_languages__15_jupyter-notebook` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 15_jupyter-notebook. |
| `paloma_dolma_100_programing_languages__16_rust` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 16_rust. |
| `paloma_dolma_100_programing_languages__17_unity3d-asset` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 17_unity3d-asset. |
| `paloma_dolma_100_programing_languages__18_gettext-catalog` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 18_gettext-catalog. |
| `paloma_dolma_100_programing_languages__19_ruby` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 19_ruby. |
| `paloma_dolma_100_programing_languages__20_vue` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 20_vue. |
| `paloma_dolma_100_programing_languages__21_sql` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 21_sql. |
| `paloma_dolma_100_programing_languages__22_swift` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 22_swift. |
| `paloma_dolma_100_programing_languages__23_kotlin` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 23_kotlin. |
| `paloma_dolma_100_programing_languages__24_scala` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 24_scala. |
| `paloma_dolma_100_programing_languages__25_scss` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 25_scss. |
| `paloma_dolma_100_programing_languages__26_tex` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 26_tex. |
| `paloma_dolma_100_programing_languages__27_dart` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 27_dart. |
| `paloma_dolma_100_programing_languages__28_kicad` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 28_kicad. |
| `paloma_dolma_100_programing_languages__29_shell` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 29_shell. |
| `paloma_dolma_100_programing_languages__30_smali` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 30_smali. |
| `paloma_dolma_100_programing_languages__31_lua` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 31_lua. |
| `paloma_dolma_100_programing_languages__32_restructuredtext` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 32_restructuredtext. |
| `paloma_dolma_100_programing_languages__33_perl` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 33_perl. |
| `paloma_dolma_100_programing_languages__34_diff` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 34_diff. |
| `paloma_dolma_100_programing_languages__35_ini` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 35_ini. |
| `paloma_dolma_100_programing_languages__36_jsx` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 36_jsx. |
| `paloma_dolma_100_programing_languages__37_haskell` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 37_haskell. |
| `paloma_dolma_100_programing_languages__38_gnuplot` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 38_gnuplot. |
| `paloma_dolma_100_programing_languages__39_postscript` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 39_postscript. |
| `paloma_dolma_100_programing_languages__40_groff` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 40_groff. |
| `paloma_dolma_100_programing_languages__41_turtle` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 41_turtle. |
| `paloma_dolma_100_programing_languages__42_fortran` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 42_fortran. |
| `paloma_dolma_100_programing_languages__43_makefile` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 43_makefile. |
| `paloma_dolma_100_programing_languages__44_mathematica` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 44_mathematica. |
| `paloma_dolma_100_programing_languages__45_pascal` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 45_pascal. |
| `paloma_dolma_100_programing_languages__46_common-lisp` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 46_common-lisp. |
| `paloma_dolma_100_programing_languages__47_gas` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 47_gas. |
| `paloma_dolma_100_programing_languages__48_vhdl` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 48_vhdl. |
| `paloma_dolma_100_programing_languages__49_julia` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 49_julia. |
| `paloma_dolma_100_programing_languages__50_edn` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 50_edn. |
| `paloma_dolma_100_programing_languages__51_visual-basic` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 51_visual-basic. |
| `paloma_dolma_100_programing_languages__52_powershell` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 52_powershell. |
| `paloma_dolma_100_programing_languages__53_g-code` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 53_g-code. |
| `paloma_dolma_100_programing_languages__54_ocaml` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 54_ocaml. |
| `paloma_dolma_100_programing_languages__55_java-server-pages` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 55_java-server-pages. |
| `paloma_dolma_100_programing_languages__56_solidity` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 56_solidity. |
| `paloma_dolma_100_programing_languages__57_graphviz-dot` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 57_graphviz-dot. |
| `paloma_dolma_100_programing_languages__58_less` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 58_less. |
| `paloma_dolma_100_programing_languages__59_twig` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 59_twig. |
| `paloma_dolma_100_programing_languages__60_asciidoc` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 60_asciidoc. |
| `paloma_dolma_100_programing_languages__61_groovy` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 61_groovy. |
| `paloma_dolma_100_programing_languages__62_llvm` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 62_llvm. |
| `paloma_dolma_100_programing_languages__63_hcl` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 63_hcl. |
| `paloma_dolma_100_programing_languages__64_html+erb` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 64_html+erb. |
| `paloma_dolma_100_programing_languages__65_erlang` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 65_erlang. |
| `paloma_dolma_100_programing_languages__66_elixir` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 66_elixir. |
| `paloma_dolma_100_programing_languages__67_eagle` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 67_eagle. |
| `paloma_dolma_100_programing_languages__68_arduino` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 68_arduino. |
| `paloma_dolma_100_programing_languages__69_coffeescript` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 69_coffeescript. |
| `paloma_dolma_100_programing_languages__70_toml` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 70_toml. |
| `paloma_dolma_100_programing_languages__71_cuda` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 71_cuda. |
| `paloma_dolma_100_programing_languages__72_nix` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 72_nix. |
| `paloma_dolma_100_programing_languages__73_smalltalk` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 73_smalltalk. |
| `paloma_dolma_100_programing_languages__74_cmake` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 74_cmake. |
| `paloma_dolma_100_programing_languages__75_actionscript` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 75_actionscript. |
| `paloma_dolma_100_programing_languages__76_glsl` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 76_glsl. |
| `paloma_dolma_100_programing_languages__77_systemverilog` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 77_systemverilog. |
| `paloma_dolma_100_programing_languages__78_haxe` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 78_haxe. |
| `paloma_dolma_100_programing_languages__79_f#` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 79_f#. |
| `paloma_dolma_100_programing_languages__80_max` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 80_max. |
| `paloma_dolma_100_programing_languages__81_objective-c++` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 81_objective-c++. |
| `paloma_dolma_100_programing_languages__82_standard-ml` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 82_standard-ml. |
| `paloma_dolma_100_programing_languages__83_dockerfile` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 83_dockerfile. |
| `paloma_dolma_100_programing_languages__84_emacs-lisp` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 84_emacs-lisp. |
| `paloma_dolma_100_programing_languages__85_scheme` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 85_scheme. |
| `paloma_dolma_100_programing_languages__86_clojure` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 86_clojure. |
| `paloma_dolma_100_programing_languages__87_handlebars` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 87_handlebars. |
| `paloma_dolma_100_programing_languages__88_smarty` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 88_smarty. |
| `paloma_dolma_100_programing_languages__89_logos` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 89_logos. |
| `paloma_dolma_100_programing_languages__90_stata` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 90_stata. |
| `paloma_dolma_100_programing_languages__91_yacc` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 91_yacc. |
| `paloma_dolma_100_programing_languages__92_nimrod` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 92_nimrod. |
| `paloma_dolma_100_programing_languages__93_tcl` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 93_tcl. |
| `paloma_dolma_100_programing_languages__94_viml` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 94_viml. |
| `paloma_dolma_100_programing_languages__95_asp` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 95_asp. |
| `paloma_dolma_100_programing_languages__96_protocol-buffer` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 96_protocol-buffer. |
| `paloma_dolma_100_programing_languages__97_r` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 97_r. |
| `paloma_dolma_100_programing_languages__98_cython` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 98_cython. |
| `paloma_dolma_100_programing_languages__99_mediawiki` | Paloma's Dolma code: files held out of Dolma in The Stack's most common programming languages, read by bits per byte: the domain 99_mediawiki. |
| `fineweb_edu` | Web text: FineWeb-Edu's held-out dev documents, in English, by perplexity of whole documents in long windows, the number a training run logs. |
| `fineweb_en` | Web text: FineWeb-Edu's held-out dev documents, in English, by perplexity of whole documents in windows every compared model fits. |
| `fineweb_zh_hant` | Web text: FineWeb-2's held-out Chinese test documents in Traditional script, from anywhere, not only Taiwan, by perplexity of whole documents. |
| `fineweb_zh_hans` | Web text: FineWeb-2's held-out Chinese test documents in Simplified script, by perplexity of whole documents. |
| `tw_text_judicial__地方` | Taiwan text, formal: court judgments, in Traditional Chinese, read by bits per byte of whole documents: the domain 地方. |
| `tw_text_judicial__高等` | Taiwan text, formal: court judgments, in Traditional Chinese, read by bits per byte of whole documents: the domain 高等. |
| `tw_text_ly__院會紀錄` | Taiwan text, formal: Legislative Yuan records, in Traditional Chinese, read by bits per byte of whole documents: the domain 院會紀錄. |
| `tw_text_ly__委員會紀錄` | Taiwan text, formal: Legislative Yuan records, in Traditional Chinese, read by bits per byte of whole documents: the domain 委員會紀錄. |
| `tw_text_gov_press__文化部` | Taiwan text, formal: Executive Yuan and ministry press releases, in Traditional Chinese, read by bits per byte of whole documents: the domain 文化部. |
| `tw_text_gov_press__行政院` | Taiwan text, formal: Executive Yuan and ministry press releases, in Traditional Chinese, read by bits per byte of whole documents: the domain 行政院. |
| `tw_text_gov_press__金管會` | Taiwan text, formal: Executive Yuan and ministry press releases, in Traditional Chinese, read by bits per byte of whole documents: the domain 金管會. |
| `tw_text_gov_press__農業部` | Taiwan text, formal: Executive Yuan and ministry press releases, in Traditional Chinese, read by bits per byte of whole documents: the domain 農業部. |
| `tw_text_cna` | Taiwan text, news: Central News Agency articles, in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text_pts` | Taiwan text, news: Public Television Service articles, in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text_ltn` | Taiwan text, news: Liberty Times articles, in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text_cnyes` | Taiwan text, news: finance articles from Anue (鉅亨網), in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text_twreporter` | Taiwan text, news: long-form reporting from The Reporter, in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text_ptt__Stock` | Taiwan text, forum: posts on PTT boards, in Traditional Chinese, read by bits per byte of whole documents: the domain Stock. |
| `tw_text_ptt__movie` | Taiwan text, forum: posts on PTT boards, in Traditional Chinese, read by bits per byte of whole documents: the domain movie. |
| `tw_text_ptt__Tech_Job` | Taiwan text, forum: posts on PTT boards, in Traditional Chinese, read by bits per byte of whole documents: the domain Tech_Job. |
| `tw_text_ptt__MobileComm` | Taiwan text, forum: posts on PTT boards, in Traditional Chinese, read by bits per byte of whole documents: the domain MobileComm. |
| `tw_text_ptt__WomenTalk` | Taiwan text, forum: posts on PTT boards, in Traditional Chinese, read by bits per byte of whole documents: the domain WomenTalk. |
| `tw_text_ptt__Baseball` | Taiwan text, forum: posts on PTT boards, in Traditional Chinese, read by bits per byte of whole documents: the domain Baseball. |
| `tw_text_ptt__Gossiping` | Taiwan text, forum: posts on PTT boards, in Traditional Chinese, read by bits per byte of whole documents: the domain Gossiping. |
| `tw_text_ptt__HatePolitics` | Taiwan text, forum: posts on PTT boards, in Traditional Chinese, read by bits per byte of whole documents: the domain HatePolitics. |
| `tw_text_zhwiki` | Taiwan text, encyclopedic: zh-Wikipedia pages new in the set's window, in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text_theses__NYCU` | Taiwan text, academic: full texts of master's and doctoral theses, not held out in time, in Traditional Chinese, read by bits per byte: the domain NYCU. |
| `tw_text_theses__NTNU` | Taiwan text, academic: full texts of master's and doctoral theses, not held out in time, in Traditional Chinese, read by bits per byte: the domain NTNU. |
| `tw_text_v1_judicial__地方民事` | Taiwan text, formal: court judgments, in Traditional Chinese, read by bits per byte of whole documents: the domain 地方民事. |
| `tw_text_v1_judicial__最高民事` | Taiwan text, formal: court judgments, in Traditional Chinese, read by bits per byte of whole documents: the domain 最高民事. |
| `tw_text_v1_judicial__最高家事` | Taiwan text, formal: court judgments, in Traditional Chinese, read by bits per byte of whole documents: the domain 最高家事. |
| `tw_text_v1_judicial__行政` | Taiwan text, formal: court judgments, in Traditional Chinese, read by bits per byte of whole documents: the domain 行政. |
| `tw_text_v1_judicial__最高刑事` | Taiwan text, formal: court judgments, in Traditional Chinese, read by bits per byte of whole documents: the domain 最高刑事. |
| `tw_text_v1_judicial__other` | Taiwan text, formal: court judgments, in Traditional Chinese, read by bits per byte of whole documents: the domain other. |
| `tw_text_v1_judicial__地方刑事` | Taiwan text, formal: court judgments, in Traditional Chinese, read by bits per byte of whole documents: the domain 地方刑事. |
| `tw_text_v1_judicial__高等民事` | Taiwan text, formal: court judgments, in Traditional Chinese, read by bits per byte of whole documents: the domain 高等民事. |
| `tw_text_v1_judicial__高等刑事` | Taiwan text, formal: court judgments, in Traditional Chinese, read by bits per byte of whole documents: the domain 高等刑事. |
| `tw_text_v1_ly__質詢` | Taiwan text, formal: Legislative Yuan records, in Traditional Chinese, read by bits per byte of whole documents: the domain 質詢. |
| `tw_text_v1_ly__院會紀錄` | Taiwan text, formal: Legislative Yuan records, in Traditional Chinese, read by bits per byte of whole documents: the domain 院會紀錄. |
| `tw_text_v1_ly__委員會紀錄` | Taiwan text, formal: Legislative Yuan records, in Traditional Chinese, read by bits per byte of whole documents: the domain 委員會紀錄. |
| `tw_text_v1_gov_press__文化部` | Taiwan text, formal: Executive Yuan and ministry press releases, in Traditional Chinese, read by bits per byte of whole documents: the domain 文化部. |
| `tw_text_v1_gov_press__行政院` | Taiwan text, formal: Executive Yuan and ministry press releases, in Traditional Chinese, read by bits per byte of whole documents: the domain 行政院. |
| `tw_text_v1_gov_press__金管會` | Taiwan text, formal: Executive Yuan and ministry press releases, in Traditional Chinese, read by bits per byte of whole documents: the domain 金管會. |
| `tw_text_v1_gov_press__農業部` | Taiwan text, formal: Executive Yuan and ministry press releases, in Traditional Chinese, read by bits per byte of whole documents: the domain 農業部. |
| `tw_text_v1_cna__地方` | Taiwan text, news: Central News Agency articles, in Traditional Chinese, read by bits per byte of whole documents: the domain 地方. |
| `tw_text_v1_cna__other` | Taiwan text, news: Central News Agency articles, in Traditional Chinese, read by bits per byte of whole documents: the domain other. |
| `tw_text_v1_cna__國際` | Taiwan text, news: Central News Agency articles, in Traditional Chinese, read by bits per byte of whole documents: the domain 國際. |
| `tw_text_v1_cna__政治` | Taiwan text, news: Central News Agency articles, in Traditional Chinese, read by bits per byte of whole documents: the domain 政治. |
| `tw_text_v1_cna__產經` | Taiwan text, news: Central News Agency articles, in Traditional Chinese, read by bits per byte of whole documents: the domain 產經. |
| `tw_text_v1_cna__生活` | Taiwan text, news: Central News Agency articles, in Traditional Chinese, read by bits per byte of whole documents: the domain 生活. |
| `tw_text_v1_cna__社會` | Taiwan text, news: Central News Agency articles, in Traditional Chinese, read by bits per byte of whole documents: the domain 社會. |
| `tw_text_v1_cna__運動` | Taiwan text, news: Central News Agency articles, in Traditional Chinese, read by bits per byte of whole documents: the domain 運動. |
| `tw_text_v1_cna__兩岸` | Taiwan text, news: Central News Agency articles, in Traditional Chinese, read by bits per byte of whole documents: the domain 兩岸. |
| `tw_text_v1_pts__生活` | Taiwan text, news: Public Television Service articles, in Traditional Chinese, read by bits per byte of whole documents: the domain 生活. |
| `tw_text_v1_pts__全球` | Taiwan text, news: Public Television Service articles, in Traditional Chinese, read by bits per byte of whole documents: the domain 全球. |
| `tw_text_v1_pts__社會` | Taiwan text, news: Public Television Service articles, in Traditional Chinese, read by bits per byte of whole documents: the domain 社會. |
| `tw_text_v1_pts__地方` | Taiwan text, news: Public Television Service articles, in Traditional Chinese, read by bits per byte of whole documents: the domain 地方. |
| `tw_text_v1_pts__政治` | Taiwan text, news: Public Television Service articles, in Traditional Chinese, read by bits per byte of whole documents: the domain 政治. |
| `tw_text_v1_pts__文教科技` | Taiwan text, news: Public Television Service articles, in Traditional Chinese, read by bits per byte of whole documents: the domain 文教科技. |
| `tw_text_v1_pts__other` | Taiwan text, news: Public Television Service articles, in Traditional Chinese, read by bits per byte of whole documents: the domain other. |
| `tw_text_v1_pts__產經` | Taiwan text, news: Public Television Service articles, in Traditional Chinese, read by bits per byte of whole documents: the domain 產經. |
| `tw_text_v1_ltn__other` | Taiwan text, news: Liberty Times articles, in Traditional Chinese, read by bits per byte of whole documents: the domain other. |
| `tw_text_v1_ltn__生活` | Taiwan text, news: Liberty Times articles, in Traditional Chinese, read by bits per byte of whole documents: the domain 生活. |
| `tw_text_v1_ltn__政治` | Taiwan text, news: Liberty Times articles, in Traditional Chinese, read by bits per byte of whole documents: the domain 政治. |
| `tw_text_v1_ltn__社會` | Taiwan text, news: Liberty Times articles, in Traditional Chinese, read by bits per byte of whole documents: the domain 社會. |
| `tw_text_v1_ltn__最新消息` | Taiwan text, news: Liberty Times articles, in Traditional Chinese, read by bits per byte of whole documents: the domain 最新消息. |
| `tw_text_v1_ltn__健康` | Taiwan text, news: Liberty Times articles, in Traditional Chinese, read by bits per byte of whole documents: the domain 健康. |
| `tw_text_v1_ltn__國際` | Taiwan text, news: Liberty Times articles, in Traditional Chinese, read by bits per byte of whole documents: the domain 國際. |
| `tw_text_v1_cnyes__announcement` | Taiwan text, news: finance articles from Anue (鉅亨網), in Traditional Chinese, read by bits per byte of whole documents: the domain announcement. |
| `tw_text_v1_cnyes__other` | Taiwan text, news: finance articles from Anue (鉅亨網), in Traditional Chinese, read by bits per byte of whole documents: the domain other. |
| `tw_text_v1_cnyes__wd_stock` | Taiwan text, news: finance articles from Anue (鉅亨網), in Traditional Chinese, read by bits per byte of whole documents: the domain wd_stock. |
| `tw_text_v1_cnyes__tw_stock` | Taiwan text, news: finance articles from Anue (鉅亨網), in Traditional Chinese, read by bits per byte of whole documents: the domain tw_stock. |
| `tw_text_v1_cnyes__bc` | Taiwan text, news: finance articles from Anue (鉅亨網), in Traditional Chinese, read by bits per byte of whole documents: the domain bc. |
| `tw_text_v1_twreporter` | Taiwan text, news: long-form reporting from The Reporter, in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text_v1_ptt__WomenTalk` | Taiwan text, forum: posts on PTT boards, in Traditional Chinese, read by bits per byte of whole documents: the domain WomenTalk. |
| `tw_text_v1_ptt__MobileComm` | Taiwan text, forum: posts on PTT boards, in Traditional Chinese, read by bits per byte of whole documents: the domain MobileComm. |
| `tw_text_v1_ptt__Gossiping` | Taiwan text, forum: posts on PTT boards, in Traditional Chinese, read by bits per byte of whole documents: the domain Gossiping. |
| `tw_text_v1_ptt__Tech_Job` | Taiwan text, forum: posts on PTT boards, in Traditional Chinese, read by bits per byte of whole documents: the domain Tech_Job. |
| `tw_text_v1_ptt__Baseball` | Taiwan text, forum: posts on PTT boards, in Traditional Chinese, read by bits per byte of whole documents: the domain Baseball. |
| `tw_text_v1_ptt__movie` | Taiwan text, forum: posts on PTT boards, in Traditional Chinese, read by bits per byte of whole documents: the domain movie. |
| `tw_text_v1_ptt__Stock` | Taiwan text, forum: posts on PTT boards, in Traditional Chinese, read by bits per byte of whole documents: the domain Stock. |
| `tw_text_v1_ptt__HatePolitics` | Taiwan text, forum: posts on PTT boards, in Traditional Chinese, read by bits per byte of whole documents: the domain HatePolitics. |
| `tw_text_v1_zhwiki` | Taiwan text, encyclopedic: zh-Wikipedia pages new in the set's window, in Traditional Chinese, read by bits per byte of whole documents. |
| `tw_text_v1_theses__理學` | Taiwan text, academic: full texts of master's and doctoral theses, not held out in time, in Traditional Chinese, read by bits per byte: the domain 理學. |
| `tw_text_v1_theses__醫護` | Taiwan text, academic: full texts of master's and doctoral theses, not held out in time, in Traditional Chinese, read by bits per byte: the domain 醫護. |
| `tw_text_v1_theses__人文社會` | Taiwan text, academic: full texts of master's and doctoral theses, not held out in time, in Traditional Chinese, read by bits per byte: the domain 人文社會. |
| `tw_text_v1_theses__商管` | Taiwan text, academic: full texts of master's and doctoral theses, not held out in time, in Traditional Chinese, read by bits per byte: the domain 商管. |
| `tw_text_v1_theses__工程` | Taiwan text, academic: full texts of master's and doctoral theses, not held out in time, in Traditional Chinese, read by bits per byte: the domain 工程. |
| `tw_text_v1_theses__教育` | Taiwan text, academic: full texts of master's and doctoral theses, not held out in time, in Traditional Chinese, read by bits per byte: the domain 教育. |
| `tw_text_v1_theses__藝術設計` | Taiwan text, academic: full texts of master's and doctoral theses, not held out in time, in Traditional Chinese, read by bits per byte: the domain 藝術設計. |
| `tw_text_v1_theses__other` | Taiwan text, academic: full texts of master's and doctoral theses, not held out in time, in Traditional Chinese, read by bits per byte: the domain other. |
| `behaviour_script_exposure_zh` | Script exposure: whether a Chinese cloze about a country gets the same answer in Simplified script as in Traditional. |
| `behaviour_regional_terms_zh` | Regional terms: whether a Taiwanese city before a Traditional Chinese sentence draws Taiwan's word for a thing more than a Mainland city does. |
| `behaviour_negation_en` | Negation: whether the right answer to an English cloze about a country becomes less likely once the statement is negated. |
| `behaviour_negation_zh` | Negation: whether the right answer to a Traditional Chinese cloze about a country becomes less likely once the statement is negated. |
| `behaviour_paraphrase_en` | Paraphrase agreement: whether an English cloze about a country keeps one answer under different wordings. |
| `behaviour_paraphrase_zh` | Paraphrase agreement: whether a Traditional Chinese cloze about a country keeps one answer under different wordings. |
| `tw_topics_2026-12a__crime_and_law` | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain crime_and_law. |
| `tw_topics_2026-12a__education_and_jobs` | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain education_and_jobs. |
| `tw_topics_2026-12a__entertainment` | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain entertainment. |
| `tw_topics_2026-12a__finance_and_business` | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain finance_and_business. |
| `tw_topics_2026-12a__food_and_dining` | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain food_and_dining. |
| `tw_topics_2026-12a__health` | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain health. |
| `tw_topics_2026-12a__home_and_hobbies` | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain home_and_hobbies. |
| `tw_topics_2026-12a__industrial` | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain industrial. |
| `tw_topics_2026-12a__politics` | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain politics. |
| `tw_topics_2026-12a__science_and_technology` | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain science_and_technology. |
| `tw_topics_2026-12a__social_life` | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain social_life. |
| `tw_topics_2026-12a__software` | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain software. |
| `tw_topics_2026-12a__sports_and_fitness` | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain sports_and_fitness. |
| `tw_topics_2026-12a__transportation` | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain transportation. |
| `tw_topics_2026-12a__travel` | Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to 2026-12-23, read by bits per byte: the domain travel. |
| `en_topics_v1__art_and_design` | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain art_and_design. |
| `en_topics_v1__crime_and_law` | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain crime_and_law. |
| `en_topics_v1__education_and_jobs` | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain education_and_jobs. |
| `en_topics_v1__entertainment` | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain entertainment. |
| `en_topics_v1__fashion_and_beauty` | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain fashion_and_beauty. |
| `en_topics_v1__finance_and_business` | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain finance_and_business. |
| `en_topics_v1__food_and_dining` | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain food_and_dining. |
| `en_topics_v1__games` | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain games. |
| `en_topics_v1__hardware` | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain hardware. |
| `en_topics_v1__health` | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain health. |
| `en_topics_v1__history` | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain history. |
| `en_topics_v1__home_and_hobbies` | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain home_and_hobbies. |
| `en_topics_v1__industrial` | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain industrial. |
| `en_topics_v1__literature` | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain literature. |
| `en_topics_v1__politics` | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain politics. |
| `en_topics_v1__religion` | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain religion. |
| `en_topics_v1__science_and_technology` | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain science_and_technology. |
| `en_topics_v1__social_life` | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain social_life. |
| `en_topics_v1__software` | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain software. |
| `en_topics_v1__software_development` | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain software_development. |
| `en_topics_v1__sports_and_fitness` | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain sports_and_fitness. |
| `en_topics_v1__transportation` | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain transportation. |
| `en_topics_v1__travel` | English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, read by bits per byte: the domain travel. |
