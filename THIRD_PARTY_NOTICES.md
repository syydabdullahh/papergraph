# Third-party notices

PaperGraph's original source code and accompanying software documentation are licensed under MIT, copyright 2026 Syed Abdullah Bin Masood. Bundled software and fonts retain their respective licenses. Research metadata and publication content follow the source terms described below. [PaperGraph MIT license](LICENSE)

## Bundled browser assets

| Component | Attribution and license | Redistribution |
| --- | --- | --- |
| [Cytoscape.js 3.33.1](web/explorer/vendor/cytoscape-3.33.1.min.js) | The Cytoscape Consortium. MIT. | Preserve the copyright and permission notices and the embedded component attributions with distributed copies. [Bundled Cytoscape.js license and notices](web/explorer/vendor/cytoscape-LICENSE.txt) |
| [Inter](web/explorer/vendor/inter-4.1.woff2) | The Inter Project Authors. SIL Open Font License 1.1 (OFL-1.1). | Keep the font under OFL and include its copyright notice and license when redistributing it. OFL restricts standalone sale of the font and governs the use of any reserved font names in modified versions. [Bundled Inter license](web/explorer/vendor/inter-OFL.txt) |

## Python dependencies

The [requirements file](requirements.txt) declares these separately installed packages. The repository includes no copies of their distributions.

| Component | Attribution and license | Use in PaperGraph |
| --- | --- | --- |
| NetworkX 3.7 | NetworkX Developers. BSD-3-Clause. [NetworkX 3.7 package and license](https://pypi.org/project/networkx/3.7/) | Graph representation and processing. Required by the runtime. |
| Requests | Kenneth Reitz and Requests contributors. Apache-2.0. [Requests package](https://pypi.org/project/requests/) · [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0) | HTTP requests in the optional OpenAlex collection and API check scripts. |
| python-dotenv | Saurabh Kumar and contributors, with upstream credits to Ted Tieken and Jacob Kaplan-Moss. BSD-3-Clause. [python-dotenv package](https://pypi.org/project/python-dotenv/) · [Upstream license and credits](https://raw.githubusercontent.com/theskumar/python-dotenv/main/LICENSE) | Environment configuration for the optional collection and API check scripts. |

Redistributions of BSD-3-Clause dependencies must retain their copyright notices, conditions, and disclaimers and observe the non-endorsement clause. If redistributing Requests, include the Apache-2.0 license, preserve applicable notices and any required `NOTICE` attributions, and identify modified files where applicable. For an installer, image, or other distribution that bundles Python packages, check the licenses and notices for the exact direct and transitive versions shipped. Requests and python-dotenv are unpinned in this repository.

The [deployment requirements](requirements-deploy.txt) install NetworkX and the following additional packages separately. Their distributions carry their own license notices.

| Component | License | Use in PaperGraph |
| --- | --- | --- |
| Uvicorn 0.55.0 | BSD-3-Clause. [Uvicorn package and attribution](https://pypi.org/project/uvicorn/0.55.0/) | ASGI server. |
| Click 8.5.1 | BSD-3-Clause. [Click package and attribution](https://pypi.org/project/click/8.5.1/) | Uvicorn dependency maintained by Pallets. |
| h11 0.16.0 | MIT. [h11 package and attribution](https://pypi.org/project/h11/0.16.0/) | Uvicorn's HTTP/1.1 protocol implementation. |

## OpenAlex metadata and research content

PaperGraph uses a fixed scholarly metadata snapshot derived from OpenAlex, maintained by Impactstory, Inc. (doing business as OpenAlex). OpenAlex releases its own data under CC0 1.0 Universal. The public snapshot preserves OpenAlex identifiers and available source provenance. Rights in publications and other third-party material follow the relevant source terms. Open-access indicators and publication links alone do not establish redistribution rights. [OpenAlex](https://openalex.org/) · [OpenAlex license documentation](https://help.openalex.org/data/licenses/) · [CC0 1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/) · [OpenAlex terms](https://openalex.org/OpenAlex_termsofservice.pdf)

PaperGraph-Public keeps metadata for all 100 collected papers. It withholds 84 available abstract texts for redistribution reasons, and 16 records originally lacked an abstract. It also withholds five exact research excerpts and their associated reviewed relationships. The public graph retains one reviewed keyword-to-method descriptor backed by metadata. That descriptor records indexing evidence. Verified method use remains unknown in this public snapshot.

Keep withheld text out of redistributed datasets, exports, and derived artifacts unless reuse has been cleared for the exact work, publication version, and intended distribution. Preserve applicable source attribution and license notices when adding cleared material. [Public evidence policy and provenance](docs/method_evidence_review.md)
