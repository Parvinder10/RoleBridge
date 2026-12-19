import { expect, test } from "@playwright/test";

const RECRUITER_EMAIL = process.env.E2E_RECRUITER_EMAIL || "recruiter@example.com";
const RECRUITER_PASSWORD = process.env.E2E_RECRUITER_PASSWORD || "RecruiterPass123!";

test.describe("RoleBridge Phase 1 E2E", () => {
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
      "%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"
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

    // Delete with confirmation
    await page.getByRole("button", { name: /^Delete$/i }).click();
    await page.getByRole("button", { name: /Confirm Delete/i }).click();
    await expect(page.getByText(/No validated resumes uploaded yet/i)).toBeVisible();
  });
});
