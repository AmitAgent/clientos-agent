"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { zodResolver } from "@hookform/resolvers/zod";
import { useQueryClient } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { Button } from "@/components/ui/button";
import { Field, textareaClass } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import {
  createOrganization,
  updateOrganization,
  type OrganizationDetail,
  type OrganizationPayload,
} from "@/features/organizations/client";
import { applyServerError, blankToNull } from "@/features/organizations/forms";

const optional = (max: number) => z.string().max(max, `At most ${max} characters`);

const schema = z.object({
  name: z.string().trim().min(1, "Name is required").max(300, "At most 300 characters"),
  industry: optional(100),
  website: optional(500),
  contact_form_url: optional(500),
  phone: optional(50),
  country: optional(100),
  state: optional(100),
  city: optional(100),
  address: optional(1000),
  notes: optional(5000),
  student_strength: z.string().trim().regex(/^\d*$/, "Whole number only, or leave it empty"),
  student_strength_source: optional(500),
  student_strength_verified_at: z.string(),
});

type Values = z.infer<typeof schema>;
const FIELDS = Object.keys(schema.shape);

function toValues(org?: OrganizationDetail): Values {
  return {
    name: org?.name ?? "",
    industry: org?.industry ?? "",
    website: org?.website ?? "",
    contact_form_url: org?.contact_form_url ?? "",
    phone: org?.phone_e164 ?? "",
    country: org?.country ?? "",
    state: org?.state ?? "",
    city: org?.city ?? "",
    address: org?.address ?? "",
    notes: org?.notes ?? "",
    student_strength: org?.student_strength?.toString() ?? "",
    student_strength_source: org?.student_strength_source ?? "",
    student_strength_verified_at: org?.student_strength_verified_at ?? "",
  };
}

function toPayload(values: Values, isEdit: boolean): OrganizationPayload {
  const payload: OrganizationPayload = { name: values.name.trim() };
  for (const key of FIELDS) {
    if (key === "name") continue;
    const value = blankToNull(values[key as keyof Values]);
    if (value !== null || isEdit) payload[key] = value;
  }
  return payload;
}

export function OrganizationForm({ organization }: { organization?: OrganizationDetail }) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const isEdit = Boolean(organization);
  const [formError, setFormError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const {
    register,
    handleSubmit,
    setError,
    reset,
    formState: { errors, isSubmitting },
  } = useForm<Values>({ resolver: zodResolver(schema), defaultValues: toValues(organization) });

  async function onSubmit(values: Values) {
    setFormError(null);
    setSaved(false);
    try {
      const payload = toPayload(values, isEdit);
      const result = organization
        ? await updateOrganization(organization.id, payload)
        : await createOrganization(payload);
      await queryClient.invalidateQueries({ queryKey: ["organizations"] });
      queryClient.setQueryData(["organization", result.id], result);
      if (organization) {
        reset(toValues(result));
        setSaved(true);
      } else {
        router.push(`/organizations/${result.id}`);
      }
    } catch (error) {
      applyServerError(error, setError, FIELDS, setFormError);
    }
  }

  return (
    <form onSubmit={handleSubmit(onSubmit)} className="space-y-4" noValidate>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Name" htmlFor="name" error={errors.name?.message} className="sm:col-span-2">
          <Input id="name" autoComplete="off" {...register("name")} />
        </Field>
        <Field label="Industry" htmlFor="industry" error={errors.industry?.message}>
          <Input id="industry" {...register("industry")} />
        </Field>
        <Field label="Website" htmlFor="website" error={errors.website?.message}>
          <Input id="website" placeholder="example.com" {...register("website")} />
        </Field>
        <Field
          label="Contact form page"
          htmlFor="contact_form_url"
          error={errors.contact_form_url?.message}
        >
          <Input
            id="contact_form_url"
            placeholder="https://example.com/contact"
            {...register("contact_form_url")}
          />
        </Field>
        <Field label="Phone" htmlFor="phone" error={errors.phone?.message}>
          <Input id="phone" placeholder="+91 98765 43210" {...register("phone")} />
        </Field>
        <Field label="Country" htmlFor="country" error={errors.country?.message}>
          <Input id="country" {...register("country")} />
        </Field>
        <Field label="State" htmlFor="state" error={errors.state?.message}>
          <Input id="state" {...register("state")} />
        </Field>
        <Field label="City" htmlFor="city" error={errors.city?.message}>
          <Input id="city" {...register("city")} />
        </Field>
        <Field
          label="Student strength"
          htmlFor="student_strength"
          error={errors.student_strength?.message}
        >
          <Input
            id="student_strength"
            inputMode="numeric"
            placeholder="Leave empty if unknown"
            {...register("student_strength")}
          />
        </Field>
        <Field
          label="Strength verified on"
          htmlFor="student_strength_verified_at"
          error={errors.student_strength_verified_at?.message}
        >
          <Input
            id="student_strength_verified_at"
            type="date"
            {...register("student_strength_verified_at")}
          />
        </Field>
        <Field
          label="Strength source"
          htmlFor="student_strength_source"
          error={errors.student_strength_source?.message}
          className="sm:col-span-2"
        >
          <Input
            id="student_strength_source"
            placeholder="Where the number came from: school website, office call, visit"
            {...register("student_strength_source")}
          />
        </Field>
        <Field
          label="Address"
          htmlFor="address"
          error={errors.address?.message}
          className="sm:col-span-2"
        >
          <textarea id="address" rows={2} className={textareaClass} {...register("address")} />
        </Field>
        <Field
          label="Notes"
          htmlFor="notes"
          error={errors.notes?.message}
          className="sm:col-span-2"
        >
          <textarea id="notes" rows={4} className={textareaClass} {...register("notes")} />
        </Field>
      </div>

      {formError && (
        <p role="alert" className="text-sm text-red-600">
          {formError}
        </p>
      )}
      {saved && (
        <p role="status" className="text-sm text-muted-foreground">
          Saved.
        </p>
      )}

      <div className="flex gap-2">
        <Button type="submit" disabled={isSubmitting}>
          {isSubmitting ? "Saving..." : isEdit ? "Save changes" : "Create organization"}
        </Button>
        {!isEdit && (
          <Button type="button" variant="outline" onClick={() => router.push("/organizations")}>
            Cancel
          </Button>
        )}
      </div>
    </form>
  );
}
