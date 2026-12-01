"use client";

import React, { useState, useEffect } from "react";
import { useApp } from "@/context/AppContext";
import { tx, uiLanguage } from "@/lib/i18n";
import { DocumentTypeSchema, SchemaFieldDefinition, ValidationRuleDefinition } from "@/types";
import { RULE_LABELS } from "@/lib/api";
import { Plus, Trash2, Save, X } from "lucide-react";

export function SchemasScreen() {
  const { schemas, addSchema, updateSchema, deleteSchema, userRole, showToast } = useApp();
  const [selectedSchemaId, setSelectedSchemaId] = useState<string>(schemas[0]?.id || "");
  const [activeTab, setActiveTab] = useState<"fields" | "rules">("fields");

  const currentSchema = schemas.find((s) => s.id === selectedSchemaId) || schemas[0];

  // Local editing state for schema
  const [schemaFields, setSchemaFields] = useState<SchemaFieldDefinition[]>(currentSchema?.fields || []);
  const [schemaRules, setSchemaRules] = useState<ValidationRuleDefinition[]>(currentSchema?.rules || []);
  const [newRuleType, setNewRuleType] = useState<ValidationRuleDefinition["ruleType"]>("not_expired");
  const [newRuleField, setNewRuleField] = useState("");
  const [newFieldKey, setNewFieldKey] = useState("");
  const [newFieldNameEn, setNewFieldNameEn] = useState("");
  const [newFieldNameAr, setNewFieldNameAr] = useState("");
  const [newFieldType, setNewFieldType] = useState<any>("string");

  // Create New Document Type state
  const [isNewModalOpen, setIsNewModalOpen] = useState(false);
  const [newTypeCode, setNewTypeCode] = useState("");
  const [newTypeNameEn, setNewTypeNameEn] = useState("");
  const [newTypeNameAr, setNewTypeNameAr] = useState("");
  const [newTypeDesc, setNewTypeDesc] = useState("");
  const [isCreatingType, setIsCreatingType] = useState(false);

  // Keep selectedSchemaId & schemaFields in sync when schemas load from API
  useEffect(() => {
    if (!currentSchema) return;
    if (!selectedSchemaId && currentSchema.id) {
      setSelectedSchemaId(currentSchema.id);
    }
    setSchemaFields(currentSchema.fields || []);
    setSchemaRules(currentSchema.rules || []);
  }, [currentSchema, selectedSchemaId]);

  const handleSelectSchema = (s: DocumentTypeSchema) => {
    setSelectedSchemaId(s.id);
    setSchemaFields(s.fields || []);
    setSchemaRules(s.rules || []);
  };

  const handleAddField = (e: React.FormEvent) => {
    e.preventDefault();
    if (!newFieldKey.trim() || !newFieldNameEn.trim()) return;

    const key = newFieldKey.trim().toLowerCase().replace(/[^a-z0-9_]+/g, "_");
    if (schemaFields.some((f) => f.key === key)) {
      showToast("error", `Field '${key}' already exists.`, "الحقل موجود بالفعل");
      return;
    }
    const newField: SchemaFieldDefinition = {
      id: `field-${Date.now()}`,
      key,
      nameEn: newFieldNameEn.trim(),
      nameAr: newFieldNameAr.trim() || newFieldNameEn.trim(),
      dataType: newFieldType,
      required: true,
      confidenceThreshold: 0.85,
      section: "general",
    };

    setSchemaFields((prev) => [...prev, newField]);
    setNewFieldKey("");
    setNewFieldNameEn("");
    setNewFieldNameAr("");
  };

  const handleRemoveField = (fieldId: string) => {
    if (schemaFields.length <= 1) {
      showToast("error", "A document type needs at least one field.", "يلزم حقل واحد على الأقل");
      return;
    }
    setSchemaFields((prev) => prev.filter((f) => f.id !== fieldId));
  };

  const handleSaveSchema = async () => {
    if (!currentSchema) return;
    try {
      const updated: DocumentTypeSchema = {
        ...currentSchema,
        fields: schemaFields,
        rules: schemaRules,
      };
      await updateSchema(updated);
    } catch {
      // Toast notification already handled by updateSchema in AppContext
    }
  };

  const handleCreateSchema = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleanCode = newTypeCode.trim().toLowerCase().replace(/[^a-z0-9_]+/g, "_");
    if (cleanCode.length < 2 || newTypeNameEn.trim().length < 2) {
      showToast("error", "Code and English name (min 2 chars) are required.", "الرمز والاسم مطلوبان");
      return;
    }
    setIsCreatingType(true);
    try {
      await addSchema({
        id: "",
        code: cleanCode as any,
        nameEn: newTypeNameEn.trim(),
        nameAr: newTypeNameAr.trim() || newTypeNameEn.trim(),
        descriptionEn: newTypeDesc.trim() || "Custom tenant extraction schema",
        descriptionAr: newTypeDesc.trim() || "مخطط استخراج مخصص",
        fields: [
          {
            id: `field-${Date.now()}`,
            key: "document_title",
            nameEn: "Document Title",
            nameAr: "عنوان المستند",
            dataType: "string",
            required: true,
            confidenceThreshold: 0.8,
            section: "general",
          },
        ],
        rules: [],
        isStandard: false,
      });
      setIsNewModalOpen(false);
      setNewTypeCode("");
      setNewTypeNameEn("");
      setNewTypeNameAr("");
      setNewTypeDesc("");
    } catch {
      // Toast notification handled in AppContext
    } finally {
      setIsCreatingType(false);
    }
  };

  const handleDeleteSchema = async (schema: DocumentTypeSchema) => {
    if (schema.isStandard) return;
    if (!confirm(tx("Delete custom document type '{0}'?", schema.nameEn))) return;
    try {
      await deleteSchema(schema.id);
      setSelectedSchemaId("");
    } catch {
      // Toast notification handled in AppContext
    }
  };

  return (
    <div className="flex flex-col gap-6">
      {/* Header (Matching screens/Schemas.dc.html) */}
      <div className="flex flex-col gap-1">
        <div className="flex items-center gap-1.5 text-xs text-zinc-400">
          <span>{tx("Configure")}</span>
          <span>/</span>
          <span>{tx("Document types")}</span>
          <span>/</span>
          <span className="font-semibold text-zinc-800 dark:text-zinc-200">{uiLanguage() === "ar" ? currentSchema?.nameAr : currentSchema?.nameEn}</span>
        </div>
        <h1 className="text-xl font-bold tracking-tight text-zinc-900 dark:text-zinc-100">
          {tx("Document Types & Extraction Schemas")}
        </h1>
        <p className="text-xs text-zinc-500">
          {tx("Configure bilingual Arabic/English field definitions, minimum confidence and validation rules.")}
        </p>
      </div>

      <div className="flex flex-col lg:flex-row gap-6 items-start">
        {/* Left: Schema Selector List */}
        <aside className="w-full lg:w-72 shrink-0 border border-zinc-200 dark:border-zinc-800 rounded-xl bg-white dark:bg-zinc-900 p-3 flex flex-col gap-2 shadow-xs">
          <div className="flex items-center justify-between px-2 py-1">
            <span className="text-xs font-bold text-zinc-400 uppercase tracking-wider">
              {tx("Registered Types")}
            </span>
            {userRole === "admin" && (
              <button
                type="button"
                onClick={() => setIsNewModalOpen(true)}
                className="text-[11px] font-semibold px-2 py-0.5 rounded-md bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 hover:opacity-90 flex items-center gap-1 cursor-pointer"
              >
                <Plus className="w-3 h-3" />
                <span>{tx("New")}</span>
              </button>
            )}
          </div>

          {schemas.map((s) => {
            const isSelected = s.id === currentSchema?.id;
            return (
              <button
                key={s.id}
                onClick={() => handleSelectSchema(s)}
                className={`p-3 rounded-lg text-start flex flex-col gap-1 transition ${
                  isSelected
                    ? "bg-zinc-100 dark:bg-zinc-800 border border-zinc-300 dark:border-zinc-700 shadow-xs"
                    : "hover:bg-zinc-50 dark:hover:bg-zinc-800/50"
                }`}
              >
                <div className="flex items-center justify-between">
                  <span className="font-bold text-xs text-zinc-900 dark:text-zinc-100">{uiLanguage() === "ar" ? s.nameAr || s.nameEn : s.nameEn}</span>
                  <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-zinc-100 text-zinc-900 border border-zinc-300 dark:bg-zinc-800 dark:text-zinc-100 dark:border-zinc-700">
                    {tx("Live")}
                  </span>
                </div>
                <span className="text-[11px] text-zinc-400 font-medium">
                  {(s.fields || []).length} {tx("fields ·")} {(s.rules || []).length} {tx("rules ·")} {s.code}
                </span>
              </button>
            );
          })}
        </aside>

        {/* Right: Schema Field Editor */}
        <main className="flex-1 w-full border border-zinc-200 dark:border-zinc-800 rounded-xl bg-white dark:bg-zinc-900 flex flex-col shadow-xs overflow-hidden">
          {/* Metadata bar */}
          <div className="p-4 border-b border-zinc-200 dark:border-zinc-800 grid grid-cols-1 sm:grid-cols-3 gap-3 bg-zinc-50/50 dark:bg-zinc-950/40">
            <div>
              <label className="text-[11px] font-semibold text-zinc-500">{tx("English Name")}</label>
              <input
                type="text"
                value={currentSchema?.nameEn || ""}
                disabled
                className="w-full mt-1 px-3 py-1.5 text-xs bg-white dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 rounded-lg text-zinc-700 dark:text-zinc-300"
              />
            </div>
            <div>
              <label className="text-[11px] font-semibold text-zinc-500">{tx("Arabic Name")}</label>
              <input
                type="text"
                dir="rtl"
                value={currentSchema?.nameAr || ""}
                disabled
                className="w-full mt-1 px-3 py-1.5 text-xs bg-white dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 rounded-lg text-zinc-700 dark:text-zinc-300"
              />
            </div>
            <div>
              <label className="text-[11px] font-semibold text-zinc-500">{tx("API Code")}</label>
              <input
                type="text"
                value={currentSchema?.code || ""}
                disabled
                className="w-full mt-1 px-3 py-1.5 text-xs bg-white dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 rounded-lg text-zinc-700 dark:text-zinc-300 font-medium"
              />
            </div>
          </div>

          {/* Tab selector */}
          <div className="flex items-center gap-1 px-4 border-b border-zinc-200 dark:border-zinc-800 text-xs font-semibold">
            <button
              onClick={() => setActiveTab("fields")}
              className={`py-3 px-3 border-b-2 transition ${
                activeTab === "fields"
                  ? "border-zinc-900 dark:border-white text-zinc-900 dark:text-zinc-100"
                  : "border-transparent text-zinc-400 hover:text-zinc-700"
              }`}
            >
              {tx("Fields (")}{schemaFields.length})
            </button>
            <button
              onClick={() => setActiveTab("rules")}
              className={`py-3 px-3 border-b-2 transition ${
                activeTab === "rules"
                  ? "border-zinc-900 dark:border-white text-zinc-900 dark:text-zinc-100"
                  : "border-transparent text-zinc-400 hover:text-zinc-700"
              }`}
            >
              {tx("Validation Rules (")}{schemaRules.length})
            </button>
          </div>

          {/* Fields Table */}
          {activeTab === "fields" ? (
            <div className="flex flex-col">
              <div className="overflow-x-auto">
                <table className="w-full text-xs text-start">
                  <thead>
                    <tr className="border-b border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-950 text-zinc-500 font-semibold">
                      <th className="p-3 text-start">{tx("Key")}</th>
                      <th className="p-3 text-start">{tx("Label (EN / AR)")}</th>
                      <th className="p-3 text-start">{tx("Type")}</th>
                      <th className="p-3 text-start">{tx("Required")}</th>
                      <th className="p-3 text-start">{tx("Min Confidence")}</th>
                      <th className="p-3 text-end">{tx("Action")}</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800/60">
                    {schemaFields.map((f) => (
                      <tr key={f.id} className="hover:bg-zinc-50/50 dark:hover:bg-zinc-800/30">
                        <td className="p-3 font-medium text-zinc-700 dark:text-zinc-300">{f.key}</td>
                        <td className="p-3">
                          <div className="flex flex-col">
                            <span className="font-semibold text-zinc-900 dark:text-zinc-100">{f.nameEn}</span>
                            <span className="text-[11px] text-zinc-400">{f.nameAr}</span>
                          </div>
                        </td>
                        <td className="p-3">
                          <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-zinc-100 dark:bg-zinc-800 text-zinc-600 dark:text-zinc-400 uppercase">
                            {f.dataType}
                          </span>
                        </td>
                        <td className="p-3">
                          <span className={f.required ? "text-zinc-900 dark:text-zinc-100 font-semibold" : "text-zinc-400"}>
                            {f.required ? tx("Required") : tx("Optional")}
                          </span>
                        </td>
                        <td className="p-3 font-medium text-zinc-500">
                          {Math.round((f.confidenceThreshold || 0.85) * 100)}%
                        </td>
                        <td className="p-3 text-end">
                          {userRole === "admin" && (
                            <button
                              type="button"
                              onClick={() => handleRemoveField(f.id)}
                              className="text-zinc-400 hover:text-rose-600 transition"
                            >
                              <Trash2 className="w-3.5 h-3.5" />
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {/* Add Field Inline Form (Admin only) */}
              {userRole === "admin" && (
                <form onSubmit={handleAddField} className="p-3 bg-zinc-50 dark:bg-zinc-950/60 border-t border-zinc-200 dark:border-zinc-800 flex flex-wrap items-center gap-2 text-xs">
                  <input
                    type="text"
                    placeholder={tx("field_key")}
                    value={newFieldKey}
                    onChange={(e) => setNewFieldKey(e.target.value)}
                    className="w-32 px-2.5 py-1.5 border border-zinc-200 dark:border-zinc-800 rounded bg-white dark:bg-zinc-900 outline-none font-medium"
                  />
                  <input
                    type="text"
                    placeholder={tx("English Label")}
                    value={newFieldNameEn}
                    onChange={(e) => setNewFieldNameEn(e.target.value)}
                    className="flex-1 min-w-[140px] px-2.5 py-1.5 border border-zinc-200 dark:border-zinc-800 rounded bg-white dark:bg-zinc-900 outline-none"
                  />
                  <input
                    type="text"
                    dir="rtl"
                    placeholder="الاسم بالعربية"
                    value={newFieldNameAr}
                    onChange={(e) => setNewFieldNameAr(e.target.value)}
                    className="flex-1 min-w-[140px] px-2.5 py-1.5 border border-zinc-200 dark:border-zinc-800 rounded bg-white dark:bg-zinc-900 outline-none"
                  />
                  <select
                    value={newFieldType}
                    onChange={(e) => setNewFieldType(e.target.value)}
                    className="w-24 px-2 py-1.5 border border-zinc-200 dark:border-zinc-800 rounded bg-white dark:bg-zinc-900 outline-none"
                  >
                    <option value="string">{tx("String")}</option>
                    <option value="date">{tx("Date")}</option>
                    <option value="number">{tx("Number")}</option>
                    <option value="currency">{tx("Currency")}</option>
                  </select>
                  <button
                    type="submit"
                    className="px-3 py-1.5 bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 font-semibold rounded hover:opacity-90 transition flex items-center gap-1"
                  >
                    <Plus className="w-3 h-3" />
                    <span>{tx("Add")}</span>
                  </button>
                </form>
              )}
            </div>
          ) : (
            /* Rules Tab */
            <div className="flex flex-col text-xs">
              <div className="p-5 divide-y divide-zinc-100 dark:divide-zinc-800/60">
                {currentSchema?.isStandard && (
                  <p className="pb-3 text-[11px] text-zinc-500">{tx("The built-in checks of standard types always run.")}</p>
                )}
                {schemaRules.length === 0 && <p className="py-3 text-zinc-400">{tx("No additional rules.")}</p>}
                {schemaRules.map((rule) => (
                  <div key={rule.id} className="py-3 flex items-center justify-between gap-3">
                    <div className="flex flex-col gap-0.5">
                      <span className="font-semibold text-zinc-900 dark:text-zinc-100">{(uiLanguage() === "ar" && RULE_LABELS[rule.ruleType]?.ar) || RULE_LABELS[rule.ruleType]?.en || rule.nameEn}</span>
                      <span className="text-[11px] font-medium text-zinc-400">{tx("Field:")} {rule.targetField}</span>
                    </div>
                    <div className="flex items-center gap-3">
                      <label className="flex items-center gap-1.5">
                        <input
                          type="checkbox"
                          checked={rule.enabled}
                          disabled={userRole !== "admin"}
                          onChange={(e) =>
                            setSchemaRules((prev) => prev.map((x) => (x.id === rule.id ? { ...x, enabled: e.target.checked } : x)))
                          }
                        />
                        <span>{rule.enabled ? tx("On") : tx("Off")}</span>
                      </label>
                      {userRole === "admin" && (
                        <button
                          type="button"
                          aria-label={tx("Remove rule")}
                          onClick={() => setSchemaRules((prev) => prev.filter((x) => x.id !== rule.id))}
                          className="text-zinc-400 hover:text-rose-600"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
              {userRole === "admin" && (
                <form
                  className="p-3 bg-zinc-50 dark:bg-zinc-950/60 border-t border-zinc-200 dark:border-zinc-800 flex flex-wrap items-center gap-2"
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (!newRuleField) return;
                    setSchemaRules((prev) => [
                      ...prev,
                      {
                        id: `rule-${Date.now()}`,
                        nameEn: RULE_LABELS[newRuleType].en,
                        nameAr: RULE_LABELS[newRuleType].ar,
                        ruleType: newRuleType,
                        targetField: newRuleField,
                        enabled: true,
                      },
                    ]);
                    setNewRuleField("");
                  }}
                >
                  <select
                    aria-label={tx("Rule")}
                    value={newRuleType}
                    onChange={(e) => setNewRuleType(e.target.value as ValidationRuleDefinition["ruleType"])}
                    className="px-2 py-1.5 border border-zinc-200 dark:border-zinc-800 rounded bg-white dark:bg-zinc-900"
                  >
                    {Object.entries(RULE_LABELS).map(([key, label]) => (
                      <option key={key} value={key}>
                        {label.en}
                      </option>
                    ))}
                  </select>
                  <select
                    aria-label={tx("Field")}
                    value={newRuleField}
                    onChange={(e) => setNewRuleField(e.target.value)}
                    className="px-2 py-1.5 border border-zinc-200 dark:border-zinc-800 rounded bg-white dark:bg-zinc-900"
                  >
                    <option value="">{tx("Choose a field")}</option>
                    {schemaFields.map((f) => (
                      <option key={f.key} value={f.key}>
                        {f.key}
                      </option>
                    ))}
                  </select>
                  <button type="submit" disabled={!newRuleField} className="px-3 py-1.5 bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 font-semibold rounded disabled:opacity-40 flex items-center gap-1">
                    <Plus className="w-3 h-3" />
                    <span>{tx("Add rule")}</span>
                  </button>
                </form>
              )}
            </div>
          )}

          {/* Footer Save Button */}
          {userRole === "admin" && (
            <div className="p-4 border-t border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 flex items-center justify-between gap-2">
              <div>
                {currentSchema && !currentSchema.isStandard && (
                  <button
                    type="button"
                    onClick={() => handleDeleteSchema(currentSchema)}
                    className="px-3 py-2 border border-rose-200 dark:border-rose-900 text-rose-700 dark:text-rose-400 hover:bg-rose-50 dark:hover:bg-rose-950/30 font-semibold text-xs rounded-lg transition flex items-center gap-1.5 cursor-pointer"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                    <span>{tx("Delete Type")}</span>
                  </button>
                )}
              </div>
              <button
                type="button"
                onClick={handleSaveSchema}
                className="px-4 py-2 bg-zinc-900 hover:bg-zinc-800 text-white dark:bg-zinc-100 dark:hover:bg-zinc-200 dark:text-zinc-900 font-semibold text-xs rounded-lg transition flex items-center gap-1.5 shadow-xs cursor-pointer"
              >
                <Save className="w-3.5 h-3.5" />
                <span>{tx("Save Schema Changes")}</span>
              </button>
            </div>
          )}
        </main>
      </div>

      {/* Create New Document Type Modal */}
      {isNewModalOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/60 backdrop-blur-xs"
          onClick={() => setIsNewModalOpen(false)}
        >
          <div
            className="w-full max-w-md bg-white dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 rounded-2xl shadow-2xl p-6 flex flex-col gap-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-bold text-zinc-900 dark:text-zinc-100">
                {tx("Create Custom Document Type")}
              </h2>
              <button
                type="button"
                onClick={() => setIsNewModalOpen(false)}
                className="p-1 rounded text-zinc-400 hover:text-zinc-600 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <form onSubmit={handleCreateSchema} className="flex flex-col gap-3 text-xs">
              <div className="flex flex-col gap-1">
                <label className="font-semibold text-zinc-600 dark:text-zinc-400">{tx("API Code")}</label>
                <input
                  type="text"
                  required
                  placeholder={tx("e.g. sop_manual")}
                  value={newTypeCode}
                  onChange={(e) => setNewTypeCode(e.target.value)}
                  className="px-3 py-2 rounded-lg border border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-950"
                />
              </div>
              <div className="flex flex-col gap-1">
                <label className="font-semibold text-zinc-600 dark:text-zinc-400">{tx("English Name")}</label>
                <input
                  type="text"
                  required
                  placeholder={tx("e.g. Company Operations Manual")}
                  value={newTypeNameEn}
                  onChange={(e) => setNewTypeNameEn(e.target.value)}
                  className="px-3 py-2 rounded-lg border border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-950"
                />
              </div>
              <div className="flex flex-col gap-1">
                <label className="font-semibold text-zinc-600 dark:text-zinc-400">{tx("Arabic Name")}</label>
                <input
                  type="text"
                  dir="rtl"
                  placeholder="دليل العمليات التشغيلية"
                  value={newTypeNameAr}
                  onChange={(e) => setNewTypeNameAr(e.target.value)}
                  className="px-3 py-2 rounded-lg border border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-950"
                />
              </div>
              <div className="flex flex-col gap-1">
                <label className="font-semibold text-zinc-600 dark:text-zinc-400">{tx("Description")}</label>
                <input
                  type="text"
                  placeholder={tx("Optional description")}
                  value={newTypeDesc}
                  onChange={(e) => setNewTypeDesc(e.target.value)}
                  className="px-3 py-2 rounded-lg border border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-950"
                />
              </div>
              <div className="flex items-center justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setIsNewModalOpen(false)}
                  className="px-3.5 py-2 rounded-lg border border-zinc-200 dark:border-zinc-800 font-semibold text-zinc-600 cursor-pointer"
                >
                  {tx("Cancel")}
                </button>
                <button
                  type="submit"
                  disabled={isCreatingType}
                  className="px-4 py-2 rounded-lg bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 font-semibold hover:opacity-90 disabled:opacity-50 cursor-pointer"
                >
                  {isCreatingType ? tx("Creating...") : tx("Create Type")}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
