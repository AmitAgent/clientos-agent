"use client";

import { useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import {
  createContact,
  deleteContact,
  listContacts,
  updateContact,
  type Contact,
  type ContactPayload,
} from "@/features/organizations/client";
import { applyServerError, blankToNull } from "@/features/organizations/forms";

const optional = (max: number) => z.string().max(max, `At most ${max} characters`);

const schema = z
  .object({
    name: optional(200),
    role: optional(200),
    email: optional(320),
    phone: optional(50),
    is_decision_maker: z.boolean(),
    is_publicly_listed: z.boolean(),
  })
  .refine((v) => v.name.trim() || v.email.trim() || v.phone.trim(), {
    message: "Enter at least a name, email or phone.",
    path: ["name"],
  });

type Values = z.infer<typeof schema>;
const FIELDS = ["name", "role", "email", "phone"];

function toValues(contact?: Contact): Values {
  return {
    name: contact?.name ?? "",
    role: contact?.role ?? "",
    email: contact?.email ?? "",
    phone: contact?.phone ?? "",
    is_decision_maker: contact?.is_decision_maker ?? false,
    is_publicly_listed: contact?.is_publicly_listed ?? false,
  };
}

function toPayload(values: Values, isEdit: boolean): ContactPayload {
  const payload: ContactPayload = {
    is_decision_maker: values.is_decision_maker,
    is_publicly_listed: values.is_publicly_listed,
  };
  for (const key of FIELDS) {
    const value = blankToNull(values[key as "name" | "role" | "email" | "phone"]);
    if (value !== null || isEdit) payload[key] = value;
  }
  return payload;
}

function ContactForm({
  orgId,
  contact,
  onDone,
}: {
  orgId: string;
  contact?: Contact;
  onDone: () => void;
}) {
  const queryClient = useQueryClient();
  const [formError, setFormError] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<Values>({ resolver: zodResolver(schema), defaultValues: toValues(contact) });

  async function onSubmit(values: Values) {
    setFormError(null);
    try {
      const payload = toPayload(values, Boolean(contact));
      if (contact) await updateContact(orgId, contact.id, payload);
      else await createContact(orgId, payload);
      await queryClient.invalidateQueries({ queryKey: ["organization", orgId, "contacts"] });
      onDone();
    } catch (error) {
      applyServerError(error, setError, FIELDS, setFormError);
    }
  }

  const prefix = contact ? `contact-${contact.id}` : "contact-new";
  return (
    <form
      onSubmit={handleSubmit(onSubmit)}
      className="space-y-4 rounded-lg border p-4"
      noValidate
      aria-label={contact ? "Edit contact" : "Add contact"}
    >
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Name" htmlFor={`${prefix}-name`} error={errors.name?.message}>
          <Input id={`${prefix}-name`} {...register("name")} />
        </Field>
        <Field label="Role" htmlFor={`${prefix}-role`} error={errors.role?.message}>
          <Input id={`${prefix}-role`} {...register("role")} />
        </Field>
        <Field label="Email" htmlFor={`${prefix}-email`} error={errors.email?.message}>
          <Input id={`${prefix}-email`} type="email" {...register("email")} />
        </Field>
        <Field label="Phone" htmlFor={`${prefix}-phone`} error={errors.phone?.message}>
          <Input id={`${prefix}-phone`} {...register("phone")} />
        </Field>
      </div>
      <div className="flex flex-wrap gap-6 text-sm">
        <label className="flex items-center gap-2">
          <input type="checkbox" {...register("is_decision_maker")} /> Decision maker
        </label>
        <label className="flex items-center gap-2">
          <input type="checkbox" {...register("is_publicly_listed")} /> Publicly listed
        </label>
      </div>
      {formError && (
        <p role="alert" className="text-sm text-red-600">
          {formError}
        </p>
      )}
      <div className="flex gap-2">
        <Button type="submit" size="sm" disabled={isSubmitting}>
          {isSubmitting ? "Saving..." : contact ? "Save contact" : "Add contact"}
        </Button>
        <Button type="button" variant="outline" size="sm" onClick={onDone}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

export function ContactsTab({ orgId, archived }: { orgId: string; archived: boolean }) {
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState<string | "new" | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const query = useQuery({
    queryKey: ["organization", orgId, "contacts"],
    queryFn: () => listContacts(orgId),
  });

  async function remove(contact: Contact) {
    const label = contact.name ?? contact.email ?? contact.phone ?? "this contact";
    if (!window.confirm(`Delete ${label}?`)) return;
    setDeleteError(null);
    try {
      await deleteContact(orgId, contact.id);
      await queryClient.invalidateQueries({ queryKey: ["organization", orgId, "contacts"] });
    } catch (error) {
      setDeleteError(error instanceof Error ? error.message : "Could not delete the contact.");
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h2 className="text-lg font-medium">Contacts</h2>
        {editing === null && !archived && (
          <Button size="sm" onClick={() => setEditing("new")}>
            Add contact
          </Button>
        )}
      </div>

      {editing === "new" && <ContactForm orgId={orgId} onDone={() => setEditing(null)} />}

      {deleteError && (
        <p role="alert" className="text-sm text-red-600">
          {deleteError}
        </p>
      )}

      {query.isPending && <div className="h-12 animate-pulse rounded-md bg-muted" role="status" />}

      {query.isError && (
        <div role="alert" className="rounded-lg border border-red-300 p-4 text-sm">
          {query.error.message}{" "}
          <Button variant="outline" size="sm" onClick={() => void query.refetch()}>
            Try again
          </Button>
        </div>
      )}

      {query.data && query.data.length === 0 && editing !== "new" && (
        <div className="rounded-lg border border-dashed p-8 text-center text-sm text-muted-foreground">
          No contacts yet.
        </div>
      )}

      <ul className="space-y-3">
        {query.data?.map((contact) =>
          editing === contact.id ? (
            <li key={contact.id}>
              <ContactForm orgId={orgId} contact={contact} onDone={() => setEditing(null)} />
            </li>
          ) : (
            <li
              key={contact.id}
              className="flex flex-wrap items-start justify-between gap-3 rounded-lg border p-4"
            >
              <div className="space-y-1 text-sm">
                <p className="font-medium">
                  {contact.name ?? "(no name)"}
                  {contact.role && (
                    <span className="font-normal text-muted-foreground"> · {contact.role}</span>
                  )}
                </p>
                {contact.email && (
                  <p>
                    {contact.email}{" "}
                    <span
                      className="text-xs text-muted-foreground"
                      title={contact.email_validity_reason ?? undefined}
                    >
                      ({contact.email_validity}
                      {contact.email_role_account && ", shared mailbox"})
                    </span>
                  </p>
                )}
                {contact.phone && <p>{contact.phone}</p>}
                <p className="text-xs text-muted-foreground">
                  {[
                    contact.is_decision_maker && "Decision maker",
                    contact.is_publicly_listed && "Publicly listed",
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </p>
              </div>
              {!archived && (
                <div className="flex gap-2">
                  <Button variant="outline" size="sm" onClick={() => setEditing(contact.id)}>
                    Edit
                  </Button>
                  <Button variant="ghost" size="sm" onClick={() => void remove(contact)}>
                    Delete
                  </Button>
                </div>
              )}
            </li>
          ),
        )}
      </ul>
    </div>
  );
}
