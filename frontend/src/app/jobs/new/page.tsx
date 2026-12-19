"use client";

import { FormEvent, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  apiFetch,
  ApiError,
  Job,
  JobRequirement,
  SkillTaxonomyItem,
  User,
} from "@/lib/api";
import { NavBar } from "@/components/NavBar";

export default function NewJobPage() {
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [skills, setSkills] = useState<SkillTaxonomyItem[]>([]);
  const [title, setTitle] = useState("");
  const [department, setDepartment] = useState("");
  const [location, setLocation] = useState("");
  const [descriptionText, setDescriptionText] = useState("");
  const [requirements, setRequirements] = useState<JobRequirement[]>([
    { requirement_type: "skill", priority: "required", label: "", min_years: null },
  ]);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    Promise.all([
      apiFetch<User>("/auth/me"),
      apiFetch<SkillTaxonomyItem[]>("/skills?limit=100"),
    ])
      .then(([u, s]) => {
        setUser(u);
        setSkills(s);
      })
      .catch((err) => {
        if (err instanceof ApiError && err.status === 401) {
          router.replace("/login");
        }
      });
  }, [router]);

  function addRequirement() {
    setRequirements((prev) => [
      ...prev,
      { requirement_type: "skill", priority: "preferred", label: "", min_years: null },
    ]);
  }

  function updateReq(index: number, patch: Partial<JobRequirement>) {
    setRequirements((prev) =>
      prev.map((r, i) => (i === index ? { ...r, ...patch } : r))
    );
  }

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const cleanReqs = requirements.filter((r) => r.label.trim().length > 0);
      const created = await apiFetch<Job>("/jobs", {
        method: "POST",
        body: JSON.stringify({
          title,
          department: department || null,
          location: location || null,
          description_text: descriptionText,
          requirements: cleanReqs,
        }),
      });
      router.push(`/jobs/${created.id}`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to create draft job.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <>
      <NavBar user={user} />
      <main className="container">
        <div className="card">
          <h1 style={{ marginTop: 0 }}>Create Draft Job</h1>
          {error && <div className="error-box">{error}</div>}
          <form onSubmit={onSubmit}>
            <div className="field">
              <label className="label" htmlFor="title">
                Job Title
              </label>
              <input
                id="title"
                className="input"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                required
                minLength={2}
              />
            </div>
            <div className="field">
              <label className="label" htmlFor="department">
                Department
              </label>
              <input
                id="department"
                className="input"
                value={department}
                onChange={(e) => setDepartment(e.target.value)}
              />
            </div>
            <div className="field">
              <label className="label" htmlFor="location">
                Location
              </label>
              <input
                id="location"
                className="input"
                value={location}
                onChange={(e) => setLocation(e.target.value)}
              />
            </div>
            <div className="field">
              <label className="label" htmlFor="description">
                Description
              </label>
              <textarea
                id="description"
                className="textarea"
                rows={4}
                value={descriptionText}
                onChange={(e) => setDescriptionText(e.target.value)}
                required
                minLength={10}
              />
            </div>

            <h3>Requirements</h3>
            {requirements.map((req, idx) => (
              <div
                key={idx}
                style={{
                  display: "grid",
                  gridTemplateColumns: "1fr 1fr 2fr 1fr",
                  gap: "0.5rem",
                  marginBottom: "0.5rem",
                }}
              >
                <select
                  className="select"
                  value={req.requirement_type}
                  onChange={(e) =>
                    updateReq(idx, {
                      requirement_type: e.target.value as JobRequirement["requirement_type"],
                    })
                  }
                >
                  <option value="skill">Skill</option>
                  <option value="experience">Experience</option>
                  <option value="education">Education</option>
                  <option value="certification">Certification</option>
                  <option value="work_auth">Work Auth</option>
                </select>
                <select
                  className="select"
                  value={req.priority}
                  onChange={(e) =>
                    updateReq(idx, {
                      priority: e.target.value as JobRequirement["priority"],
                    })
                  }
                >
                  <option value="required">Required</option>
                  <option value="preferred">Preferred</option>
                </select>
                <input
                  className="input"
                  list="onet-skills"
                  placeholder="Skill or requirement label"
                  value={req.label}
                  onChange={(e) => {
                    const matched = skills.find(
                      (s) => s.canonical_name.toLowerCase() === e.target.value.toLowerCase()
                    );
                    updateReq(idx, {
                      label: e.target.value,
                      skill_id: matched ? matched.id : null,
                    });
                  }}
                />
                <input
                  type="number"
                  step="0.5"
                  min="0"
                  className="input"
                  placeholder="Min yrs"
                  value={req.min_years ?? ""}
                  onChange={(e) =>
                    updateReq(idx, {
                      min_years: e.target.value ? Number(e.target.value) : null,
                    })
                  }
                />
              </div>
            ))}
            <datalist id="onet-skills">
              {skills.map((s) => (
                <option key={s.id} value={s.canonical_name} />
              ))}
            </datalist>

            <div style={{ display: "flex", gap: "0.75rem", marginTop: "1rem" }}>
              <button type="button" className="btn btn-secondary" onClick={addRequirement}>
                Add Requirement
              </button>
              <button type="submit" className="btn" disabled={submitting}>
                {submitting ? "Saving draft..." : "Save Draft Job"}
              </button>
            </div>
          </form>
        </div>
      </main>
    </>
  );
}
