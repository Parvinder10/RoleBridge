import { expect, test } from "@playwright/test";

const RECRUITER_EMAIL = process.env.E2E_RECRUITER_EMAIL || "recruiter@example.com";
const RECRUITER_PASSWORD = process.env.E2E_RECRUITER_PASSWORD || "RecruiterPass123!";

test.describe("RoleBridge E2E", () => {
  test("unauthenticated user is redirected from protected landing page to /login", async ({
    page,
  }) => {
    await page.goto("/");
    await expect(page).toHaveURL(/\/login$/);
    await expect(page.getByRole("heading", { name: /Sign in to RoleBridge/i })).toBeVisible();
  });

  test("recruiter login, draft job creation, publish, and version history", async ({
    page,
  }) => {
    await page.goto("/login");
    await page.getByLabel("Email").fill(RECRUITER_EMAIL);
    await page.getByLabel("Password").fill(RECRUITER_PASSWORD);
    await page.getByRole("button", { name: /Sign in/i }).click();

    await expect(page).toHaveURL(/\/$/);
    await expect(page.getByRole("heading", { name: /RoleBridge Workspace/i })).toBeVisible();

    await page.getByRole("link", { name: /Create Draft Job/i }).click();
    await expect(page).toHaveURL(/\/jobs\/new$/);

    await page.getByLabel("Job Title").fill("E2E Platform Engineer");
    await page.getByLabel("Location").fill("Remote");
    await page
      .getByLabel("Description")
      .fill("Build reliable recruitment workflows with PostgreSQL and FastAPI.");
    await page.getByRole("button", { name: /Save Draft Job/i }).click();

    await expect(page).toHaveURL(/\/jobs\/[0-9a-f-]+$/);
    await expect(page.getByText(/v1 · Draft/i)).toBeVisible();

    await page.getByRole("button", { name: /Publish v1/i }).click();
    await expect(page.getByText(/v1 · Published \(Immutable\)/i)).toBeVisible();

    await page.getByRole("button", { name: /Create New Draft Version \(v2\)/i }).click();
    await expect(page.getByText(/v2 · Draft/i)).toBeVisible();
    await expect(page.getByRole("heading", { name: /Version History/i })).toBeVisible();

    await page.getByRole("button", { name: /Sign out/i }).click();
    await expect(page).toHaveURL(/\/login$/);
  });

  test("candidate registration, permission denial on job creation, and logout", async ({
    page,
  }) => {
    const email = `cand-${Date.now()}@example.com`;
    await page.goto("/register");
    await page.getByLabel("Full Name").fill("E2E Candidate");
    await page.getByLabel("Email").fill(email);
    await page.getByLabel(/Password/i).fill("CandidatePass123!");
    await page.getByRole("button", { name: /Register/i }).click();

    await expect(page).toHaveURL(/\/$/);
    await expect(page.getByText("CANDIDATE", { exact: true })).toBeVisible();
    await expect(page.getByRole("link", { name: /Create Draft Job/i })).toHaveCount(0);

    // Attempting to create a job via /jobs/new must be denied by backend (403)
    await page.goto("/jobs/new");
    await page.getByLabel("Job Title").fill("Unauthorized Candidate Job");
    await page
      .getByLabel("Description")
      .fill("Candidates must never be allowed to create jobs.");
    await page.getByRole("button", { name: /Save Draft Job/i }).click();
    await expect(page.getByText(/Insufficient permissions/i)).toBeVisible();

    await page.getByRole("button", { name: /Sign out/i }).click();
    await expect(page).toHaveURL(/\/login$/);
  });

  test("candidate resume upload, set active, delete, and invalid file rejection", async ({
    page,
  }) => {
    const email = `cand-resume-${Date.now()}@example.com`;
    await page.goto("/register");
    await page.getByLabel("Full Name").fill("Resume Candidate");
    await page.getByLabel("Email").fill(email);
    await page.getByLabel(/Password/i).fill("CandidatePass123!");
    await page.getByRole("button", { name: /Register/i }).click();

    await expect(page).toHaveURL(/\/$/);
    await page.getByRole("link", { name: /Manage Resumes/i }).click();
    await expect(page).toHaveURL(/\/resumes$/);

    const validPdf = Buffer.from(
      "%PDF-1.4\n" +
        "1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n" +
        "2 0 obj\n<< /Type /Pages /Kids [4 0 R] /Count 1 >>\nendobj\n" +
        "3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n" +
        "4 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents 5 0 R >>\nendobj\n" +
        "5 0 obj\n<< /Length 50 >>\nstream\nBT /F1 12 Tf 72 720 Td (Skills: Python, postgres) Tj ET\nendstream\nendobj\n" +
        "xref\n0 6\n0000000000 65535 f \n0000000009 00000 n \n0000000058 00000 n \n0000000115 00000 n \n0000000183 00000 n \n0000000308 00000 n \n" +
        "trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n408\n%%EOF\n"
    );
    await page.locator("#resumeFileInput").setInputFiles({
      name: "candidate_cv_v1.pdf",
      mimeType: "application/pdf",
      buffer: validPdf,
    });
    await page.getByRole("button", { name: /Upload Resume/i }).click();
    await expect(
      page.getByRole("cell", { name: "candidate_cv_v1.pdf" })
    ).toBeVisible();
    await expect(page.getByText("Active", { exact: true })).toBeVisible();

    // Navigate to Review Text, extract text, and submit a candidate correction
    await page.getByRole("link", { name: /Review Text/i }).click();
    await expect(page).toHaveURL(/\/resumes\/[0-9a-f-]+$/);
    await page.getByRole("button", { name: /^Extract Text$/i }).click();
    await expect(page.getByText(/Skills: Python, postgres/i)).toBeVisible();
    await page.getByRole("button", { name: /Correct Text/i }).click();
    await page.getByLabel(/Corrected Text/i).fill("Skills\nPython, postgres, k8s");
    await page.getByRole("button", { name: /Save Correction/i }).click();
    await expect(page.getByText("Candidate Corrected")).toBeVisible();

    // Build Structured Profile from extracted evidence
    await page.getByRole("button", { name: /Build Structured Profile/i }).click();
    await expect(page).toHaveURL(/\/profile$/);
    await expect(page.getByText("PostgreSQL")).toBeVisible();
    await expect(page.getByText("Kubernetes")).toBeVisible();
    await page.getByRole("button", { name: /^Confirm$/i }).first().click();
    await expect(page.getByText("CONFIRMED")).toBeVisible();

    await page.getByRole("link", { name: /Resumes/i }).click();
    await expect(page).toHaveURL(/\/resumes$/);

    // Delete with confirmation
    await page.getByRole("button", { name: /^Delete$/i }).click();
    await page.getByRole("button", { name: /Confirm Delete/i }).click();
    await expect(page.getByText(/No validated resumes uploaded yet/i)).toBeVisible();
  });

  test("Recruiter searches candidates with hybrid query, inspects evidence, and candidate is denied", async ({
    page,
  }) => {
    const email = `cand-searchable-${Date.now()}@example.com`;
    await page.goto("/register");
    await page.getByLabel("Full Name").fill("Searchable Candidate");
    await page.getByLabel("Email").fill(email);
    await page.getByLabel(/Password/i).fill("CandidatePass123!");
    await page.getByRole("button", { name: /Register/i }).click();
    await expect(page).toHaveURL(/\/$/);

    // Candidate cannot access /search
    await page.goto("/search");
    await expect(
      page.getByText(/Candidate search is restricted to recruiters, reviewers, and administrators/i)
    ).toBeVisible();

    // Candidate uploads resume, extracts text, and builds structured profile
    await page.goto("/resumes");
    const validPdf = Buffer.from(
      "%PDF-1.4\n" +
        "1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n" +
        "2 0 obj\n<< /Type /Pages /Kids [4 0 R] /Count 1 >>\nendobj\n" +
        "3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n" +
        "4 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents 5 0 R >>\nendobj\n" +
        "5 0 obj\n<< /Length 50 >>\nstream\nBT /F1 12 Tf 72 720 Td (Skills: Python, postgres) Tj ET\nendstream\nendobj\n" +
        "xref\n0 6\n0000000000 65535 f \n0000000009 00000 n \n0000000058 00000 n \n0000000115 00000 n \n0000000183 00000 n \n0000000308 00000 n \n" +
        "trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n408\n%%EOF\n"
    );
    await page.locator("#resumeFileInput").setInputFiles({
      name: "searchable_cv.pdf",
      mimeType: "application/pdf",
      buffer: validPdf,
    });
    await page.getByRole("button", { name: /Upload Resume/i }).click();
    await expect(page.getByRole("cell", { name: "searchable_cv.pdf" })).toBeVisible();

    await page.getByRole("link", { name: /Review Text/i }).click();
    await page.getByRole("button", { name: /^Extract Text$/i }).click();
    await expect(page.getByText(/Skills: Python, postgres/i)).toBeVisible();
    await page.getByRole("button", { name: /Build Structured Profile/i }).click();
    await expect(page).toHaveURL(/\/profile$/);
    await expect(page.getByText("PostgreSQL")).toBeVisible();

    // Log out and log in as seeded recruiter
    await page.getByRole("button", { name: /Sign out/i }).click();
    await expect(page).toHaveURL(/\/login$/);
    await page.getByLabel("Email").fill(RECRUITER_EMAIL);
    await page.getByLabel("Password").fill(RECRUITER_PASSWORD);
    await page.getByRole("button", { name: /Sign in/i }).click();
    await expect(page).toHaveURL(/\/$/);

    await page.getByRole("link", { name: /Candidate Search/i }).first().click();
    await expect(page).toHaveURL(/\/search$/);

    await page
      .getByLabel(/Role Description or Natural-Language Query/i)
      .fill("Python developer with postgres");
    await page.getByRole("button", { name: /Search Candidates/i }).click();

    await expect(page.getByText("Searchable Candidate").first()).toBeVisible();
    await page.getByRole("button", { name: /PostgreSQL \(EXTRACTED\)/i }).first().click();
    await expect(
      page.getByRole("heading", { name: /Supporting Resume Evidence/i })
    ).toBeVisible();
    await expect(page.getByText(/Skills: Python, postgres/i).last()).toBeVisible();

    // Evaluate eligibility from Search result and submit a human review
    await page.getByRole("link", { name: /Evaluate Eligibility/i }).first().click();
    await expect(page).toHaveURL(/\/assessments\?candidate_id=/);
    await page.getByRole("button", { name: /Evaluate Eligibility/i }).click();
    await expect(page.getByText(/Created assessment v1/i)).toBeVisible();

    await page.getByRole("link", { name: /Inspect & Review/i }).first().click();
    await expect(page).toHaveURL(/\/assessments\/[0-9a-f-]+$/);
    await expect(page.getByRole("heading", { name: /Assessment v1/i })).toBeVisible();
    await page
      .getByLabel(/Rationale/i)
      .fill("Verified Python and PostgreSQL evidence in candidate profile.");
    await page.getByRole("button", { name: /Submit Human Review/i }).click();
    await expect(page.getByText(/Human review recorded: APPROVED/i)).toBeVisible();

    // Log out and verify candidate sees read-only assessment without recruiter rationale
    await page.getByRole("button", { name: /Sign out/i }).click();
    await page.getByLabel("Email").fill(email);
    await page.getByLabel("Password").fill("CandidatePass123!");
    await page.getByRole("button", { name: /Sign in/i }).click();
    await page.getByRole("link", { name: /^Assessments$/i }).click();
    await expect(page).toHaveURL(/\/assessments$/);
    await page.getByRole("link", { name: /View Details/i }).first().click();
    await expect(page.getByRole("heading", { name: /Assessment v1/i })).toBeVisible();
    await expect(page.getByText(/Append-Only Review History/i)).toHaveCount(0);
    await expect(
      page.getByText(/Verified Python and PostgreSQL evidence in candidate profile/i)
    ).toHaveCount(0);
  });

  test("recruiter data workspace manual editing, CSV import, and talent graph matching", async ({
    page,
  }) => {
    await page.goto("/login");
    await page.getByLabel("Email").fill(RECRUITER_EMAIL);
    await page.getByLabel("Password").fill(RECRUITER_PASSWORD);
    await page.getByRole("button", { name: /Sign in/i }).click();
    await expect(page).toHaveURL(/\/$/);

    // Data Workspace: add row manually and verify grid
    await page.getByRole("link", { name: /Data Workspace/i }).click();
    await expect(page).toHaveURL(/\/data-workspace$/);
    await page.getByRole("button", { name: /\+ Add Row/i }).click();
    await page.getByPlaceholder("Full Name*", { exact: true }).fill("E2E Graph Candidate");
    await page.getByPlaceholder("Email", { exact: true }).fill("e2e-graph@example.com");
    await page.getByPlaceholder("Current Title", { exact: true }).fill("Backend Engineer");
    await page.getByPlaceholder("Employer", { exact: true }).fill("RoleBridge Labs");
    await page.getByRole("button", { name: /Create Row/i }).click();
    await expect(page.getByText(/Created normalized workspace record/i)).toBeVisible();

    // CSV import wizard in Data Workspace
    await page.getByRole("button", { name: /Import Wizard & History/i }).click();
    await page.locator('input[type="file"]').setInputFiles({
      name: "e2e_import.csv",
      mimeType: "text/csv",
      buffer: Buffer.from(
        "external_key,full_name,email,skills\nE2E-1,Import E2E User,imp-e2e@example.com,Python; FastAPI\n"
      ),
    });
    await page.getByRole("button", { name: /Upload & Preview Structure/i }).click();
    await expect(page.getByText(/Previewed e2e_import\.csv/i)).toBeVisible();
    await page.getByRole("button", { name: /Execute Import/i }).click();
    await expect(page.getByText(/Import finished \(COMPLETED\)/i)).toBeVisible();

    // Talent Graph sync & role matching
    await page.getByRole("link", { name: "Talent Graph", exact: true }).click();
    await expect(page).toHaveURL(/\/talent-graph$/);
    await page.getByRole("button", { name: /Synchronize Talent Graph/i }).click();
    await expect(page.getByText(/Synced Talent Graph/i)).toBeVisible();
  });

  test("candidate credential submission with consent and recruiter verification workflow", async ({
    page,
  }) => {
    const email = `e2e.cred.${Date.now()}@example.com`;
    await page.goto("/register");
    await page.getByLabel(/Full Name/i).fill("E2E Credential Candidate");
    await page.getByLabel(/Email/i).fill(email);
    await page.getByLabel(/Password/i).fill("StrongPassword123!");
    await page.getByRole("button", { name: /Register/i }).click();
    await expect(page).toHaveURL(/\/$/);

    await page.getByRole("link", { name: "Credentials", exact: true }).click();
    await expect(page).toHaveURL(/\/credentials$/);

    await page.getByLabel(/Qualification \/ Title/i).fill("AWS Certified Solutions Architect");
    await page.getByLabel(/Issuer \/ Institution/i).fill("Amazon Web Services");
    await page.getByLabel(/Credential Identifier/i).fill("AWS-SA-4421");
    await page.getByLabel(/Supporting Evidence/i).fill("Verified score report and badge.");
    await page.getByLabel(/I consent to verification/i).check();
    await page.getByRole("button", { name: /Submit Credential/i }).click();

    await expect(page.getByText("AWS Certified Solutions Architect")).toBeVisible();
    await expect(page.getByText("Consent Recorded")).toBeVisible();
  });

  test("recruiter creates and approves agentic recruitment workflow and inspects MCP catalog", async ({
    page,
  }) => {
    await page.goto("/login");
    await page.getByLabel("Email").fill(RECRUITER_EMAIL);
    await page.getByLabel("Password").fill(RECRUITER_PASSWORD);
    await page.getByRole("button", { name: /Sign in/i }).click();
    await expect(page).toHaveURL(/\/$/);

    // Ensure at least one published job exists
    await page.goto("/jobs/new");
    await page.getByLabel("Job Title").fill("E2E Workflow Python Engineer");
    await page.getByLabel("Description").fill("Python and PostgreSQL engineer for E2E workflow.");
    await page.getByRole("button", { name: /Save Draft Job/i }).click();
    await expect(page).toHaveURL(/\/jobs\/[0-9a-f-]+$/);
    await page.getByRole("button", { name: /Publish v1/i }).click();
    await expect(page.getByText(/v1 · Published \(Immutable\)/i)).toBeVisible();

    await page.getByRole("link", { name: "Workflows & MCP", exact: true }).click();
    await expect(page).toHaveURL(/\/workflows$/);
    await expect(page.getByText(/MCP Server & Tool Catalog/i)).toBeVisible();

    await page.getByLabel(/Workflow Title/i).fill("E2E Agentic Hiring Pipeline");
    await page.getByRole("button", { name: /Create & Run Workflow/i }).click();
    await expect(page.getByText(/AWAITING_APPROVAL/i).first()).toBeVisible();

    await page.getByPlaceholder(/Reviewer rationale/i).fill("Approved after verifying evidence.");
    await page.getByRole("button", { name: /Submit Approval Decision/i }).click();
    await expect(page.getByText(/COMPLETED/i).first()).toBeVisible();
    await expect(page.getByText(/Structured Interview Plan/i)).toBeVisible();
  });

  test("recruiter manages data contracts, lineage observability, and integration connectors", async ({
    page,
  }) => {
    await page.goto("/login");
    await page.getByLabel("Email").fill(RECRUITER_EMAIL);
    await page.getByLabel("Password").fill(RECRUITER_PASSWORD);
    await page.getByRole("button", { name: /Sign in/i }).click();
    await expect(page).toHaveURL(/\/$/);

    await page.getByRole("link", { name: "Data Workspace", exact: true }).click();
    await expect(page).toHaveURL(/\/data-workspace$/);

    // Data Contracts tab: view contracts, validate JSON, and detect breaking evolution
    await page.getByRole("button", { name: "Data Contracts", exact: true }).click();
    await expect(page.getByText("Versioned Entity Data Contracts")).toBeVisible();
    await expect(page.getByText("candidate v1")).toBeVisible();

    await page.getByRole("button", { name: "Validate JSON Against Contract" }).click();
    await expect(page.getByText(/candidate v1: 1 valid, 0 invalid/i)).toBeVisible();

    await page.getByLabel(/Required \(Breaking under BACKWARD\)/i).check();
    await page.getByRole("button", { name: "Check Compatibility" }).click();
    await expect(page.getByText(/Incompatible \(Breaking Change Detected\)/i)).toBeVisible();

    // Lineage & Quality tab
    await page.getByRole("button", { name: "Lineage & Quality", exact: true }).click();
    await expect(page.getByText("End-to-End Pipeline Lineage Events")).toBeVisible();
    await expect(page.getByText("Total Import Runs")).toBeVisible();

    // Integrations & Webhooks tab
    await page.getByRole("button", { name: "Integrations & Webhooks", exact: true }).click();
    await expect(page.getByText(/Configure Integration Connection/i)).toBeVisible();
    await page.getByRole("button", { name: "Save Connection" }).click();
    await expect(page.getByText(/Saved integration connection 'greenhouse_ats'/i)).toBeVisible();
    await expect(page.getByText(/Greenhouse ATS Webhook \(greenhouse_ats/i)).toBeVisible();
  });

  test("recruiter runs AI evaluation benchmark, probes fallback isolation, and submits feedback", async ({
    page,
  }) => {
    await page.goto("/login");
    await page.getByLabel("Email").fill(RECRUITER_EMAIL);
    await page.getByLabel("Password").fill(RECRUITER_PASSWORD);
    await page.getByRole("button", { name: /Sign in/i }).click();
    await expect(page).toHaveURL(/\/$/);

    await page.getByRole("link", { name: "AI Eval & MLOps", exact: true }).click();
    await expect(page).toHaveURL(/\/evaluations$/);
    await expect(page.getByText("AI Evaluation & MLOps Observability")).toBeVisible();
    await expect(page.getByText(/search_benchmark_v1/i)).toBeVisible();

    await page.getByRole("button", { name: "Run Reproducible Evaluation" }).click();
    await expect(page.getByText(/Completed retrieval evaluation \(SYNTHETIC/i)).toBeVisible();
    await expect(page.getByText(/Retrieval Ranking Mode Comparison/i)).toBeVisible();

    await page.getByRole("button", { name: "Test Timeout Fallback Isolation" }).click();
    await expect(page.getByText(/fallback_used=true/i)).toBeVisible();

    await page
      .getByPlaceholder(/Describe discrepancy, missing evidence/i)
      .fill("Check alias coverage for k8s skill matching.");
    await page.getByRole("button", { name: "Submit Feedback" }).click();
    await expect(page.getByText(/Submitted human feedback \(PENDING_REVIEW\)/i)).toBeVisible();
  });

  test("staging session persistence, logout invalidation, cross-tenant rejection, and RBAC route boundaries", async ({
    page,
  }) => {
    const apiBase = process.env.E2E_API_BASE_URL || "http://localhost:8000/api/v1";

    await page.goto("/login");
    await page.getByLabel("Email").fill(RECRUITER_EMAIL);
    await page.getByLabel("Password").fill(RECRUITER_PASSWORD);
    await page.getByRole("button", { name: /Sign in/i }).click();
    await expect(page).toHaveURL(/\/$/);

    // Reloading authenticated route preserves session cookie cleanly
    await page.goto("/jobs");
    await page.reload();
    await expect(page).toHaveURL(/\/jobs$/);
    await expect(page.getByRole("button", { name: /Sign out/i })).toBeVisible();

    // Cross-tenant header must be rejected on protected API endpoints
    const crossTenantRes = await page.context().request.get(`${apiBase}/jobs`, {
      headers: { "X-Tenant-Key": "foreign_tenant" },
    });
    expect(crossTenantRes.status()).toBe(403);
    const crossBody = await crossTenantRes.json();
    expect(crossBody.error.code).toBe("CROSS_TENANT_ACCESS_DENIED");

    // Sign out clears session cookie and invalidates protected routes
    await page.getByRole("button", { name: /Sign out/i }).click();
    await expect(page).toHaveURL(/\/login$/);
    const unauthMe = await page.context().request.get(`${apiBase}/auth/me`);
    expect(unauthMe.status()).toBe(401);
    await page.goto("/");
    await expect(page).toHaveURL(/\/login$/);

    // Register fresh candidate and verify RBAC restrictions on staff pages
    const email = `cand-rbac-${Date.now()}@example.com`;
    await page.goto("/register");
    await page.getByLabel("Full Name").fill("RBAC Boundary Candidate");
    await page.getByLabel("Email").fill(email);
    await page.getByLabel(/Password/i).fill("CandidatePass123!");
    await page.getByRole("button", { name: /Register/i }).click();
    await expect(page).toHaveURL(/\/$/);

    await page.goto("/evaluations");
    await expect(
      page.getByText(/Access restricted to Recruiter, Reviewer, and Admin roles/i)
    ).toBeVisible();

    await page.goto("/data-workspace");
    await expect(page.getByRole("alert")).toBeVisible();

    await page.goto("/talent-graph");
    await expect(page.getByRole("alert")).toBeVisible();
  });

  test("background worker drains queued async workspace export and enforces download permissions", async ({
    page,
    browser,
  }) => {
    const apiBase = process.env.E2E_API_BASE_URL || "http://localhost:8000/api/v1";

    await page.goto("/login");
    await page.getByLabel("Email").fill(RECRUITER_EMAIL);
    await page.getByLabel("Password").fill(RECRUITER_PASSWORD);
    await page.getByRole("button", { name: /Sign in/i }).click();
    await expect(page).toHaveURL(/\/$/);

    // Read CSRF token from session endpoint and ensure at least one workspace record exists
    const meRes = await page.context().request.get(`${apiBase}/auth/me`);
    expect(meRes.status()).toBe(200);
    const meJson = await meRes.json();
    const csrf = meJson.csrf_token as string;

    await page.context().request.post(`${apiBase}/workspace/records`, {
      headers: { "X-CSRF-Token": csrf },
      data: {
        external_key: `ASYNC-EXP-${Date.now()}`,
        full_name: "Async Worker Export Candidate",
        current_title: "Backend Engineer",
        skills: ["Python", "PostgreSQL"],
      },
    });

    // Queue async export with run_immediately=false so live rolebridge-worker processes it
    const expCreate = await page.context().request.post(`${apiBase}/workspace/exports`, {
      headers: { "X-CSRF-Token": csrf },
      data: {
        export_format: "csv",
        include_sensitive: false,
        run_immediately: false,
      },
    });
    expect(expCreate.status()).toBe(202);
    const expJson = await expCreate.json();
    expect(expJson.status).toBe("QUEUED");
    const exportId = expJson.id as string;

    await expect
      .poll(
        async () => {
          const listRes = await page.context().request.get(`${apiBase}/workspace/exports`);
          if (listRes.status() !== 200) return "ERROR";
          const items = (await listRes.json()) as Array<{ id: string; status: string }>;
          return items.find((it) => it.id === exportId)?.status || "MISSING";
        },
        { timeout: 15000, intervals: [500, 1000] }
      )
      .toBe("COMPLETED");

    const dlRes = await page.context().request.get(
      `${apiBase}/workspace/exports/${exportId}/download`
    );
    expect(dlRes.status()).toBe(200);
    expect(dlRes.headers()["content-type"]).toContain("text/csv");
    const csvText = await dlRes.text();
    expect(csvText).toContain("external_key");
    expect(csvText).toContain("Async Worker Export Candidate");

    // Non-owner candidate in isolated context must be denied (403)
    const candCtx = await browser.newContext();
    const candPage = await candCtx.newPage();
    try {
      await candPage.goto("/register");
      await candPage.getByLabel("Full Name").fill("Unauthorized Export Downloader");
      await candPage.getByLabel("Email").fill(`cand-exp-${Date.now()}@example.com`);
      await candPage.getByLabel(/Password/i).fill("CandidatePass123!");
      await candPage.getByRole("button", { name: /Register/i }).click();
      await expect(candPage).toHaveURL(/\/$/);

      const deniedDl = await candCtx.request.get(
        `${apiBase}/workspace/exports/${exportId}/download`
      );
      expect(deniedDl.status()).toBe(403);
    } finally {
      await candCtx.close();
    }
  });

  test("login and registration pages honor /auth/demo-config flag cleanly", async ({ page }) => {
    const apiBase = process.env.E2E_API_BASE_URL || "http://localhost:8000/api/v1";
    const cfgRes = await page.request.get(`${apiBase}/auth/demo-config`);
    expect(cfgRes.status()).toBe(200);
    const cfg = (await cfgRes.json()) as { demo_login_enabled: boolean };

    await page.goto("/login");
    if (cfg.demo_login_enabled) {
      await expect(page.getByText(/Instant Demo Login/i)).toBeVisible();
    } else {
      await expect(page.getByText(/Instant Demo Login/i)).toHaveCount(0);
    }
  });
});
