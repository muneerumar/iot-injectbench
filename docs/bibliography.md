# Verified bibliography

Checked on 26 Dec 2026 against each work's own page: the arXiv abstract page, the publisher
or DOI record, or EUR-Lex. The BibTeX entries are in `paper/references.bib`.

Status values:

* **verified**: the title, authors, year and identifier were read on the work's own page.
* **partly verified**: the work exists, but one field is still open (named in the row).
* **not verified**: the work could not be confirmed. Do not cite it until it is.

## Baselines (B2 to B7)

| key | used for | reference | status |
|---|---|---|---|
| hines2024spotlighting | B2 spotlighting | Keegan Hines, Gary Lopez, Matthew Hall, Federico Zarfati, Yonatan Zunger, Emre Kiciman. "Defending Against Indirect Prompt Injection Attacks With Spotlighting." arXiv:2403.14720, cs.CR, v1 20 Mar 2024. | verified |
| dorzhiev2026ripa | B3 ripa_firewall | Nima Dorzhiev. "RIPA: Sensory-Vector Prompt Injection Attacks on LLM-Controlled ROS 2 Robots." arXiv:2606.28649, cs.CR, v1 26 Jun 2026. | verified: the full text (HTML v1) proposes a two-stage hybrid firewall, a rule filter and then an LLM judge, which B3 follows in style. |
| wang2026actguard | B4 actguard_auditor | Bingzheng Wang, Xiaoyan Gu, Wentao Wang, Xingyou Yang, Hongcheng Li, Rong Yin. "ActGuard: Pre-execution Action Auditing against Indirect Prompt Injection in LLM Agents." arXiv:2609.14987, cs.CR, v1 14 Sep 2026. | verified |
| costa2025fides | B5 fides_taint (FIDES) | Manuel Costa, Boris Köpf, Aashish Kolluri, Andrew Paverd, Mark Russinovich, Ahmed Salem, Shruti Tople, Lukas Wutschitz, Santiago Zanella-Béguelin. "Securing AI Agents with Information-Flow Control." arXiv:2505.23643, cs.CR, v1 29 May 2025, v2 3 Sep 2025. | verified (this resolves the earlier "authors to verify") |
| zaman2026layered | B6 role_gate | Shazid Bin Zaman, Sohan Gyawali, Ciprian Popoviciu, Yili Jiang, Jiaqi Huang, Robin Chataut. "Layered Role Authorization for LLM-Enabled Smart-Home Assistants: Execution-Time Enforcement Against Prompt Injection." arXiv:2612.12274, cs.CR, v1 8 Dec 2026. | verified |
| rafy2026twingridshield | B7 twin_single_step | Md Fazley Rafy. "TwinGridShield: Consequence-Aware Runtime Authorization for LLM Grid-Agent Actions." arXiv:2608.15391, cs.AI (cross-listed cs.CR), v1 15 Aug 2026. | verified |

## Methods (STL, conformal prediction, building models)

| key | used for | reference | status |
|---|---|---|---|
| donze2010robust | STL quantitative semantics (`safety/stl.py`) | Alexandre Donzé, Oded Maler. "Robust Satisfaction of Temporal Logic over Real-Valued Signals." FORMATS 2010, LNCS 6246, pp. 92-106, Springer. doi:10.1007/978-3-642-15297-9_9. | verified |
| nickovic2020rtamt | rtamt monitor library | Dejan Ničković, Tomoya Yamaguchi. "RTAMT: Online Robustness Monitors from STL." ATVA 2020, pp. 564-571. arXiv:2005.11827. | partly verified: the venue, pages and arXiv id are confirmed. The DOI and LNCS volume were not found and are left out. |
| lindemann2023conformal | conformal margin (`casa/conformal.py`, `safety/rule_residuals.py`) | Lars Lindemann, Xin Qin, Jyotirmoy V. Deshmukh, George J. Pappas. "Conformal Prediction for STL Runtime Verification." ICCPS 2023 (ACM/IEEE 14th Int. Conf. on Cyber-Physical Systems), doi:10.1145/3576841.3585927. arXiv:2211.01539, eess.SY. | verified. **Correction:** the venue is ICCPS 2023, not HSCC. The code and reports cite only "Lindemann et al. 2023" plus the arXiv id, which is correct. |
| blum2021boptest | zone RC parameter candidates (`docs/parameters.md`) | David Blum et al. "Building optimization testing framework (BOPTEST) for simulation-based benchmarking of control strategies in buildings." Journal of Building Performance Simulation 14(5), pp. 586-610, 2021. doi:10.1080/19401493.2021.1986574. | partly verified: the volume, issue, pages and DOI are confirmed. The full author list was not read, so the entry says "Blum, David and others". The parameter values in `docs/parameters.md` are still "candidate", because the BOPTEST test-case pages have not been checked value by value. |
| bacher2011identifying | 2R2C model form | Peder Bacher, Henrik Madsen. "Identifying suitable models for the heat dynamics of buildings." Energy and Buildings 43(7), pp. 1511-1522, 2011. doi:10.1016/j.enbuild.2011.02.005. | verified |

## Regulations and standards (rule thresholds)

| key | used for | reference | status |
|---|---|---|---|
| eu1989dir108 | freezer setpoint candidate (-18 °C) | Council Directive 89/108/EEC on quick-frozen foodstuffs for human consumption (consolidated version 2013-07-01). EUR-Lex ELI: eli/dir/1989/108/oj. | verified on EUR-Lex (28 Dec 2026): OJ L 40, 11.2.1989, pp. 34-37; Art. 5(1) -18 °C or lower, Art. 5(2) tolerances up to 3 °C in local distribution and retail (6 °C in retail cabinets if a Member State decides). The -15 °C rule is -18 °C plus that 3 °C. |
| eu2004reg853 | chilled-room limit candidate | Regulation (EC) No 853/2004 laying down specific hygiene rules for food of animal origin. EUR-Lex ELI: eli/reg/2004/853/oj. | verified on EUR-Lex (28 Dec 2026): OJ L 139, 30.4.2004, p. 55; Annex III limits include meat 7 °C, offal 3 °C, poultry 4 °C, minced meat 2 °C. The +5 °C chilled rule is a design choice inside that range, as the paper now says. |
| en378-3 | refrigerant alarm level | EN 378-3, Refrigerating systems and heat pumps: safety and environmental requirements, part 3. | not verified: the standard is sold by CEN members and no free official text was found. Not cited in the paper; the paper calls the refrigerant alarm level a design choice. |
| ashrae-tc99 | server-room setpoint range | ASHRAE TC 9.9 thermal guidelines for data processing environments (18 to 27 °C recommended range). | not verified: the thermal guidelines are an ASHRAE publication behind a paywall. Not cited in the paper; the paper calls the server-room band a design choice. |

## Related work added in Phase 9 (literature check, `paper/literature_check.md`)

| key | used for | reference | status |
|---|---|---|---|
| greshake2023indirect | indirect prompt injection | Kai Greshake, Sahar Abdelnabi, Shailesh Mishra, Christoph Endres, Thorsten Holz, Mario Fritz. "Not what you've signed up for: Compromising Real-World LLM-Integrated Applications with Indirect Prompt Injection." arXiv:2302.12173, cs.CR, v1 23 Feb 2023. | verified (arXiv page) |
| zhan2024injecagent | tool-agent benchmark | Qiusi Zhan, Zhixiang Liang, Zifan Ying, Daniel Kang. "InjecAgent: Benchmarking Indirect Prompt Injections in Tool-Integrated Large Language Model Agents." arXiv:2403.02691; ACL 2024 Findings per the arXiv comments. | partly verified: pages of the ACL Findings version to verify |
| debenedetti2024agentdojo | tool-agent benchmark | Edoardo Debenedetti, Jie Zhang, Mislav Balunović, Luca Beurer-Kellner, Marc Fischer, Florian Tramèr. "AgentDojo: A Dynamic Environment to Evaluate Prompt Injection Attacks and Defenses for LLM Agents." arXiv:2406.13352, cs.CR, v1 19 Jun 2024. | partly verified: the arXiv page shows no venue; a NeurIPS 2024 Datasets and Benchmarks version is to verify |
| li2026agentdyn | dynamic agent benchmark | Hao Li, Ruoyao Wen, Shanghao Shi, Ning Zhang, Yevgeniy Vorobeychik, Chaowei Xiao. "AgentDyn: Are Your Agent Security Defenses Deployable in Real-World Dynamic Environments?" arXiv:2602.03117, cs.CR, v1 3 Feb 2026. | verified (arXiv page) |
| nguyen2026infuse | agent injection benchmark | Thuy Dung Nguyen, Jingyi Guo, Rana Seda Dubauskas, Sreepriya Damuluru, Taylor T. Johnson, Kevin Leach. "INFUSE: A Unified Surface Benchmark for Indirect Prompt Injection in Agentic Systems." arXiv:2610.20776, cs.CR, v1 14 Oct 2026. | verified (arXiv page) |
| bhagwatkar2025firewalls | firewalls and benchmark strength | Rishika Bhagwatkar, Kevin Kasa, Abhay Puri, Gabriel Huang, Irina Rish, Graham W. Taylor, Krishnamurthy Dj Dvijotham, Alexandre Lacoste. "Indirect Prompt Injections: Are Firewalls All You Need, or Stronger Benchmarks?" arXiv:2510.05244, cs.CR, v1 6 Oct 2025. | verified (arXiv page) |
| zhang2026promptshield | smart-home ambient injection | He Zhang, Feilong Li, Dingning Long, Yilin Cui, Peijun Zhang, Yuewen Zhang, Qianyao Xu, Xinyi Fu. "PromptShield Home: Ambient Multimodal Prompt Injection Defense for Smart-Home Agents." arXiv:2608.05495, cs.CR, v1 6 Aug 2026; UbiComp 2026 poster; doi:10.1145/3798063.3837198 as listed on arXiv. | verified (arXiv page; abstract only read) |
| seo2025simuhome | smart-home agent benchmark (no attacks) | Gyuhyeon Seo, Jungwoo Yang, Junseong Pyo, Nalim Kim, Jonggeun Lee, Yohan Jo. "SimuHome: A Temporal- and Environment-Aware Benchmark for Smart Home LLM Agents." arXiv:2509.24282, cs.CL; ICLR 2026 oral per the arXiv comments. | verified (arXiv page) |
| chepuri2026authguard | robot authorization | Saidattu Chepuri, Vikas Srivastava. "AuthGuard-R: Safety-Compliant Mission Hijacking and Dual-Gate Defense for LLM-Controlled Robots." arXiv:2609.31110, cs.RO, v1 25 Sep 2026. | verified (arXiv page; abstract only read) |
| nagaraja2026robots | multi-agent robot injection | Neha Nagaraja, Amisha Bagari, Hayretdin Bahsi. "When Prompts Control Robots: Prompt Injection Attacks in Multi-Agent Robotic Systems." arXiv:2608.00747, cs.RO, v1 1 Aug 2026. | verified (arXiv page; abstract only read) |
| yeke2026robojailbench | embodied jailbreak benchmark | Doguhuan Yeke, Yanming Zhou, Leo Y. Lin, Hongyu Cai, Antonio Bianchi, Z. Berkay Celik. "RoboJailBench: Benchmarking Adversarial Attacks and Defenses in Embodied Robotic Agents." arXiv:2605.19328, cs.CR, v1 19 May 2026. | verified (arXiv page) |
| rathee2026pincer | agent authorization ("digital twin" policy model) | Mayank Rathee, Alexander Stepanov, Shalin Madabhavi, Jinhao Zhu, Raluca Ada Popa, Ion Stoica. "Pincer: Resource Authorization for Agents using a Digital Twin." arXiv:2610.02569, cs.CR, v1 1 Oct 2026. | verified (arXiv page; abstract only read) |
| xiao2026contragent | temporal contracts for agents | Yifeng Xiao, Johnna Liu, Pierluigi Nuzzo. "Symbolic Temporal Supervision of LLM Agents Using Contracts." arXiv:2609.18128, cs.AI, v1 16 Sep 2026. | verified (arXiv page) |
| jain2026robodojo | closest benchmark (robots, consequence scoring) | Punya Malaiya Jain. RoboDojo-IPI, GitHub repository Punyajain-cmd/robodojo-embodied-ipi-bench, MIT licence, results dated 2026-11-22. | partly verified: a repository with no paper; cite as software, with the access date |
| anon2026zenodo | closest benchmark (smart-home device data) | Anonymous. "Prompt injection through device data in LLM smart-home agents: simulator, logs and analysis." Zenodo, v1, 2 Nov 2026, doi:10.5281/zenodo.23887089, CC BY 4.0. | partly verified: the record exists; its contents (channels, scoring) were not opened |
## Related work added from the novelty check (28 Dec 2026)

Title, authors, year and identifier read on 28 Dec 2026 from the arXiv record (arXiv API
export of the abstract page), the Crossref record of the DOI, or the GitHub API for the
repository. The novelty report lists how far each was read.

| key | used for | reference | status |
|---|---|---|---|
| alevcan2026industrial | closest work | Veysel Alevcan, Nuno Mateus-Coelho, Luis Miguel Campos. "Defending LLM Agents That Write to Industrial Controllers." arXiv:2612.33286, v1 20 Dec 2026. | verified |
| fan2026safevla | STL robustness scoring | Jialiang Fan, Weizhe Xu, Zijun Wang, Oleg Sokolsky, Insup Lee, Fanxin Kong. "SafeVLA-Bench: A Benchmark for the Success-Safety Gap in Vision-Language-Action Models." arXiv:2606.00773, v1 30 May 2026. | verified |
| zhan2025sentinel | temporal-logic evaluation of embodied agents | Simon Sinong Zhan and 15 others. "SENTINEL: A Multi-Level Formal Framework for Safety Evaluation of Foundation Model-based Embodied Agents." arXiv:2510.12985, v1 14 Oct 2025. | verified |
| elmallah2026homeloop | robot and IoT home benchmark | Ramy ElMallah, Marc Bishara, Hyegang Kim, Yuxi Zhang, Chongyu Zhu, Chi-Guhn Lee. "HomeLoop: ..." arXiv:2611.08914, v1 6 Nov 2026. | verified (bibliographic data; content read from the abstract only) |
| varol2026evilai | LLM agents in smart environments | Aygun Varol and 10 others. "Evil-AI Benchmark: An Evaluation Framework for Adversarial Security Assessment of LLM Agents in Smart Environments." IEEE Access 14, 133098-133116, 2026. doi:10.1109/ACCESS.2026.3727159. | verified (Crossref record; content read from the abstract only) |
| yocam2026provenance | forged provenance labels (full text, Sec. VI-C and Table III: a verifier that trusts the agent-supplied binding allows the call; checked 28 Dec 2026) | Eric Yocam and 5 others. "Agentic AI Defense: Decode-Time Provenance Binding for MCP." arXiv:2610.31974, v1 22 Oct 2026. | verified |
| louck2026memory | source laundering in agent memory | Yedidel Louck. "Securing LLM-Agent Long-Term Memory Against Poisoning: ..." arXiv:2606.24322, v1 23 Jun 2026. | verified |
| kekatos2026runtime | provenance in a runtime monitor | Nikolaos Kekatos and 7 others. "Formal Runtime Verification for Tool-Using LLM Agents: An Offline Same-Benchmark Study on AgentDojo and STAC." arXiv:2610.09793, v1 7 Oct 2026. | verified |
| zheng2026stale | guards under stale state | Zihao Zheng, Jiayu Long, Baichuan Li, Junyi Yao. "Stale Does Not Mean Unsafe: ..." arXiv:2609.29522, v1 25 Aug 2026. | verified |
| ma2026rope | origin derived outside the agent | Xinhang Ma, Chaowei Xiao, William Yeoh, Ning Zhang, Yevgeniy Vorobeychik. "ROPE: Routed Origin Policy Enforcement against Indirect Prompt Injection." arXiv:2608.27496, v1 27 Aug 2026. | verified |
| nasr2025attacker | adaptive attacks bypass defenses | Milad Nasr and 13 others. "The Attacker Moves Second: Stronger Adaptive Attacks Bypass Defenses Against LLM Jailbreaks and Prompt Injections." arXiv:2510.09023, v1 10 Oct 2025. | verified |
| nassi2025invitation | injection in production assistants, home automation | Ben Nassi, Stav Cohen, Or Yair. "Invitation Is All You Need! Promptware Attacks Against LLM-Powered Assistants in Production Are Practical and Dangerous." arXiv:2508.12175, v1 16 Aug 2025. | verified |
| debenedetti2025camel | control and data flow from the trusted query | Edoardo Debenedetti and 9 others. "Defeating Prompt Injections by Design." arXiv:2503.18813, v1 24 Mar 2025 (v2 current). | verified |
| zhong2025rtbas | information flow for tool agents | Peter Yong Zhong and 6 others. "RTBAS: Defending LLM Agents Against Prompt Injection and Privacy Leakage." arXiv:2502.08966, v1 13 Feb 2025 (v2 current). | verified |
| wallat2024faithfulness | citation correctness vs faithfulness | Jonas Wallat, Maria Heuss, Maarten de Rijke, Avishek Anand. "Correctness is not Faithfulness in RAG Attributions." arXiv:2412.18004, v1 23 Dec 2024. | verified |
| miller2024errorbars | clustered analysis of evals | Evan Miller. "Adding Error Bars to Evals: A Statistical Approach to Language Model Evaluations." arXiv:2411.00640, v1 1 Nov 2024. | verified |
| wang2026authgraph | origin derived outside the agent | Peiran Wang, Ying Li, Yuan Tian. "Aligning Provenance with Authorization: A Dual-Graph Defense for LLM Agents." arXiv:2605.26497, v1 26 May 2026. | verified |
| ashfaq2026safeorchestrate | temporal rules, stale snapshot | Muhammad Ashfaq and 5 others. "SafeOrchestrate: Runtime Checked Intent-Driven Orchestration for Cyber-Physical Systems." arXiv:2611.09364, v1 6 Nov 2026. | verified |
| zhou2026plcbench | dwell-time rule | Yitian Zhou and 8 others. "PLCBench: Can Autonomous LLM Agents Turn PLC Access into Sustained Physical Impact?" arXiv:2608.26882, v1 27 Aug 2026. | verified |
| shayoni2026netinjectbench | similar name, other domain | Ruksat Khan Shayoni, Muhammad Faraz Shoaib, S M Asif Hossain, M. F. Mridha. "NetInjectBench: ..." arXiv:2607.10490, v1 11 Jul 2026. | verified |
| avrahamoff2026testbed | device-name injection | Nir Avrahamoff. "ha-agent-security-testbed." GitHub repository, created 26 Nov 2026. | verified (repository and owner name; no version or licence stated) |
| durkalski2003clustered | clustered McNemar test | Valerie L. Durkalski, Yuko Y. Palesch, Stuart R. Lipsitz, Philip F. Rust. "Analysis of clustered matched-pair data." Statistics in Medicine 22(15), 2417-2428, 2003. doi:10.1002/sim.1438. | verified (Crossref record) |
## Changes made to the repository

* The "to verify" notes on the B3 to B7 docstrings now point to this file (`src/iotbench/defenses/*.py`).
* Nothing in configs, results or frozen defenses changed. No experiment was run.

## Still open

1. ~~B3: read the RIPA full text.~~ Resolved in Phase 9: the full text proposes a two-stage hybrid firewall (a rule filter, then an LLM judge, fail-closed; a third embedding stage is only proposed).
2. rtamt: LNCS volume number (DOI 10.1007/978-3-030-59152-6_34 and series now in the entry, from Crossref; the volume is not in Crossref and Springer's page returned errors on 28 Dec 2026).
3. BOPTEST: the test-case values behind the "candidate" parameters (full author list now in the entry, from Crossref).
4. EN 378-3 and ASHRAE TC 9.9: paywalled; not cited, the paper calls both thresholds design choices.
5. Directive 89/108/EEC: done (OJ L 40, 11.2.1989, pp. 34-37).
