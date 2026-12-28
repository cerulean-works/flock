"""Past papers of 高考三級 and 普考, Taiwan's senior and junior civil-service exams, ROC years 113 to 115: their single-answer questions in ten domains, one task each, in tw_mock_exams' format, read from a private dataset. Held out: reported only."""

from flock.eval.tasks.base import RowFields
from flock.eval.tasks.suite import Suite
from flock.eval.tasks.tw_mock_exams import Subject, exam_task

# Private: only members of the Cerulean organization can run these tasks. Every `test` row was
# read and passed before the set was frozen, so no row is filtered here.
CIVIL_PAPER_TASKS = tuple(
    exam_task(
        domain,
        prefix="civil",
        repo="cerulean-works/civil-exams",
        revision="ea91661bc46397144c82e1441fcf39dbede9d5b9",
        private=True,
        # The paper's year (ROC calendar), exam, subject and paper (its subject code), the item's
        # number, then where the row comes from (`moex`, or `tmmluplus_shot` for a copied shot)
        # and its read. Not the passage, stem or options: rows name only metadata.
        row_fields=RowFields(
            meta=("year", "exam", "subject", "paper", "number", "source", "check"),
        ),
        about=(
            "Real 高考三級 and 普考 papers, Taiwan's civil-service exams: {subject} questions, in "
            "{language}, as multiple choice, held out and reported only."
        ),
    )
    # The ten domains group the papers' subjects by name: every paper of a subject sits in one
    # domain, and both exams' papers of a subject share it. Six domains match a TMMLU+ subject:
    # their header names it as TMMLU+ does and their 5 shots are its dev rows in file order, which
    # the dataset's `dev` holds as copies, so the prompt is TMMLU+'s and the two differ by their
    # test items only. The other four take the set's own shots: the shortest self-contained 113
    # items, by the mock exams' rule (stage 009, D4), held out of `test`.
    for domain in (
        # TMMLU+ `chinese_language_and_literature`.
        Subject(
            "chinese",
            "國文",
            (
                "747755318cf0788f5ca0aa2936b171ae16535fb0",
                "06df17a228ec3bf61faff794a4429eb18ec82c58",
                "838e98394c1d5b19e70902d64c2202d9be0c8175",
                "59625fcd3b1d599bff6a4ac5e1e81afb1a1169ba",
                "d75e4ec47f28c4043b08146134725cd196e75fd2",
            ),
        ),
        # 法學知識與英文: the Constitution, 法學緒論 and English, in one paper.
        Subject(
            "law_english",
            "法學知識與英文",
            (
                "974c612494decba3770f24fb1c9210c8f6ddd34b",
                "6725c7e930678b7fcafe44cdc3ea89aab05b961c",
                "7a8844b3636d6a492b2e2434fc15fdce62d9a328",
                "0225a63a6d4f74e9044675dfc011d274aa90a952",
                "bc7e26eb4e0e971bedda6f327e519448ad49395c",
            ),
        ),
        # TMMLU+ `administrative_law`.
        Subject(
            "administrative_law",
            "行政法",
            (
                "6fa999ad0eb3a884500f0d1a03bb830189cf6275",
                "8000f6b27b37f4ca22a03debacc170cb33f0cf7d",
                "cd61a7a220ca33ce9fdc37a410abdb29d63d9d9d",
                "30e0417ff865ed08dbc39abfc2ff4436e70ad873",
                "6fe73fbb0c26f3eb3c6908d73f9dbb29d5b18054",
            ),
        ),
        # 民法, 刑法 and 國籍與戶政.
        Subject(
            "civil_criminal_law",
            "民法與刑法",
            (
                "9312ec16214c40d79bdc1c754980abd1fdc657c4",
                "096d248b1475ba0d02fd8e39163a684412bf9cd3",
                "4b760c31398f1a699aa78af74c7070af53b8196e",
                "964357616ac34201c1b26a5f5f0336ca4fedc4cb",
                "a169897b80de1d5bb07c516fcfb469410be4f049",
            ),
        ),
        # TMMLU+ `taxation`.
        Subject(
            "taxation",
            "稅務",
            (
                "c38863990d88e0bfff8932e018076d657bd1e424",
                "7930f40ca4d26affd58c9953cc045441e30483bf",
                "4a44db42a52b16052ba79552659a5a490604163c",
                "7a29588dc8aca71fd635fbcbbcc12b6e61b22d64",
                "6c03fbb17dae082f5ef50265ee3c220d15673684",
            ),
        ),
        # TMMLU+ `accounting`: the papers of 會計, 審計 and their 法規.
        Subject(
            "accounting",
            "會計學",
            (
                "2937a4ec9a29ea5f71b9e19322191049e2bea215",
                "f1e469be86e363d790c63dc0a5ebb1ecdfa4c38d",
                "c0e77d8db9b0d2a2af0cac3b92071e238a90c2e5",
                "214b5321dcd9ce15d7e177370ccb62a04bc268e8",
                "0f8c4d192f1703924272ff959690eb77e549e934",
            ),
        ),
        # TMMLU+ `economics`: the papers of 經濟學, 財政學 and 貨幣銀行.
        Subject(
            "economics",
            "經濟學",
            (
                "0cc48fcfb85595d74c84491007c0712d31a30521",
                "7ee62bb67e3b45ac55604f2c4a6a72a24abf3e2c",
                "6371877964865620cdc0cde4730ac1ba18df7928",
                "2b2803a88e3bf7d780226842d7b5409624520fe6",
                "f3d920521e6dfd33e113b9c159b9c9d3cd11d72e",
            ),
        ),
        # 行政學, 政治學, 地方自治, 社會工作, 社會政策, 衛生行政, 海洋事務 and 圖書資訊.
        Subject(
            "public_admin",
            "公共行政",
            (
                "1141aee71a98cb4531c7cb80fac3d4bec2e267db",
                "4eb23004e2fe1434a90d9110bdc3f3d29ad2e906",
                "87213e09797e04898b2e95e0c850b17c64026469",
                "4b62b8acce8eeb0b2ea31645aac43489d16a25a9",
                "df7cbc1c06dd8e3ca968e38cb40dea6cf614a069",
            ),
        ),
        # TMMLU+ `computer_science`: 普考's 計算機概要.
        Subject(
            "computer",
            "資訊工程",
            (
                "e169e8f4ecb2b2154e8425a9457ac991295b2efd",
                "27de2bcf2f1d0297d3bdbe261650903f5e118645",
                "2582bb4fbb9ac09085a6979f1e6996ad73496062",
                "60adacace400b304103226b7a063fb54782ba5a5",
                "aca61fa238e3b1110b60d3dbd027ba5956daa410",
            ),
        ),
        # 普考's 動物解剖生理學概要.
        Subject(
            "animal_physiology",
            "動物解剖生理學",
            (
                "421b30ea106a919ad4f5969707a5d4ddb36074ef",
                "cf7a9936e2ba14e90dac32b43f9957efac77d46b",
                "341c8050f6ac3adcc1a2c875fae7189d9ec4477d",
                "f92e84be6985d1d68dbf044b1bc06f03e16c665a",
                "b279c1806804697f8baa85a066c08dcfcbd78f9c",
            ),
        ),
    )
)

# The domains' unweighted mean, as TMMLU+'s subjects.
CIVIL = Suite(
    "heldout:civil",
    CIVIL_PAPER_TASKS,
    about=(
        "Real 高考三級 and 普考 papers, Taiwan's civil-service exams, in TMMLU+'s prompt: held "
        "out, reported only and never used for a decision."
    ),
)
