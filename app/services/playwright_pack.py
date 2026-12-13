"""Native Playwright runners for inspected website checks. Evidence stays in JSON."""

import json
import re
from dataclasses import dataclass
from typing import Literal

from app.services.website_inspection import WebsiteInspectionError
from automation import TEMPLATE_DIRECTORY

TEMPLATES = TEMPLATE_DIRECTORY / "playwright"


@dataclass(frozen=True)
class Runner:
    language: Literal["csharp", "java", "javascript", "typescript"]
    label: str
    extension: str
    framework: Literal["NUnit", "JUnit 5", "Playwright Test"]
    runtime: str
    install: str
    run: str
    suite_filter: str

    @property
    def entry(self) -> str:
        name = "Website.spec" if self.extension in {"js", "ts"} else "WebsiteTest"
        return f"Reqnroll/{name}.{self.extension}"


def node_runner(typescript: bool) -> Runner:
    return Runner(
        "typescript" if typescript else "javascript",
        "TypeScript" if typescript else "JavaScript",
        "ts" if typescript else "js",
        "Playwright Test",
        "Node.js 22+",
        "npm install\nnpx playwright install chromium",
        "npm test",
        " -- --grep @",
    )


RUNNERS = (
    Runner(
        "csharp",
        "C#",
        "cs",
        "NUnit",
        "net10.0",
        "dotnet build\npwsh bin/Debug/net10.0/playwright.ps1 install chromium",
        "dotnet test --results-directory TestResults/Reports",
        " --filter TestCategory=",
    ),
    Runner(
        "java",
        "Java",
        "java",
        "JUnit 5",
        "Java 17+ and Maven",
        "mvn test-compile\nmvn org.codehaus.mojo:exec-maven-plugin:3.5.0:java "
        '-Dexec.mainClass=com.microsoft.playwright.CLI -Dexec.args="install chromium"',
        "mvn test",
        " -Dsuite=",
    ),
    node_runner(True),
    node_runner(False),
)


def select_runner(prompt: str) -> Runner | None:
    text = re.sub(r"https?://\S+", "", prompt, flags=re.I)
    playwright = re.search(r"\bplaywright\b", text, re.I)
    choices = [
        runner
        for runner in RUNNERS
        if re.search(
            rf"(?<!\w)(?:{re.escape(runner.label)}|{runner.language}|{runner.extension})(?!\w)",
            text,
            re.I,
        )
    ]
    unsupported = re.search(r"\b(python|cypress|ruby|kotlin)\b", text, re.I)
    if (
        playwright
        and len(choices) == 1
        and not unsupported
        and not re.search(r"\bselenium\b", text, re.I)
    ):
        return choices[0]
    if playwright or unsupported or any(r.language != "csharp" for r in choices):
        raise WebsiteInspectionError(
            "We currently support Selenium with C# or Playwright with one language. "
            "Choose C#, Java, TypeScript or JavaScript for Playwright."
        )
    return None


def playwright_assets(runner: Runner) -> dict[str, str]:
    page = f"Pages/WebsitePage.{runner.extension}"
    files = {
        ".gitignore": "node_modules/\ntarget/\nobj/\nbin/\n"
        "TestResults/Reports/*\n!TestResults/Reports/README.md\n",
        "README.md": f"""# Playwright website checks in {runner.label}

Use {runner.framework} with {runner.runtime}. Review the URLs and selectors in
Input/CaseData.Json and run only against an authorized site. Run from the project root.

```sh
{runner.install}
{runner.run}
```

The native runner in {runner.entry} reads each check from Input/CaseData.Json.
Features contains review copies of the scenarios. No BDD plugin is needed.
Each check starts with a clean browser context.

## Run a single suite

"""
        + "".join(
            f"- `{runner.run}{runner.suite_filter}{suite}`\n"
            for suite in ("smoke", "sanity", "regression")
        ),
    }
    if runner.extension in {"cs", "java"}:
        project = "pom.xml" if runner.extension == "java" else "Automation.csproj"
        files[project] = (TEMPLATES / project).read_text()
        for name in (page, runner.entry):
            files[name] = (TEMPLATES / (name.split("/")[-1] + ".tmpl")).read_text()
        return files
    ts = runner.extension == "ts"
    deps = {"@playwright/test": "1.61.0"}
    if ts:
        deps.update({"typescript": "5.9.3", "@types/node": "^22.0.0"})
        files["tsconfig.json"] = json.dumps(
            {
                "compilerOptions": {
                    "target": "ES2022",
                    "module": "CommonJS",
                    "strict": True,
                    "noEmit": True,
                },
                "include": ["Pages", "Reqnroll"],
            },
            indent=2,
        )
    files["package.json"] = json.dumps(
        {
            "private": True,
            "scripts": {"test": "playwright test --output=TestResults/Reports"},
            "devDependencies": deps,
        },
        indent=2,
    )
    files[runner.entry] = (TEMPLATES / "Website.spec.node").read_text()
    files[page] = (
        (TEMPLATES / "WebsitePage.node")
        .read_text()
        .replace("@types@", 'import type { Page } from "@playwright/test";' if ts else "")
        .replace("@page@", "readonly page: Page" if ts else "page")
        .replace("@string@", ": string" if ts else "")
        .replace("@case@", ": Record<string, string>" if ts else "")
    )
    return files
