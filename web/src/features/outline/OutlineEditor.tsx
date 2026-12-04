import { useEffect, useMemo, useRef, useState } from "react";
import { api, localizeError } from "../../api/client";
import type { Presentation, PresentationOutline, TemplateItem } from "../../entities/types";
import { ArrowLeftIcon, CopyIcon, PlusIcon, TrashIcon } from "../../components/Icons";
import {
  outlineTitle,
  toEditableOutlineContent,
  toStoredOutlineContent,
} from "./outlineFormat";
import "./outlineProgress.css";
import "./outlineWorkspace.css";
import { teacherReviewMessages } from "./outlineFeedback";
import { ContentReviewPanel } from "./ContentReviewPanel";
import { outlineSignature } from "./contentReview";
import { OutlineIcon as WorkIcon } from "./OutlineIcon";

const DEFAULT_TEMPLATE_ID = "general";
const AI_VISUAL_TEMPLATE_ID = "ai-visual";
const CLASSROOM_TEMPLATE_ID = "kindergarten-classroom";
const EDITOR_BASE =
  import.meta.env.VITE_EDITOR_BASE_URL ?? "http://127.0.0.1:5001";

const ACTIVITY_LABELS: Record<string, string> = {
  observe: "观察", imitate: "动作模仿", move: "动作游戏", choose: "选择",
  guess: "猜测", match: "配对", classify: "分类", sequence: "排序",
  discuss: "交流", recall: "回顾",
};

const DISPLAY_NAMES: Record<string, string> = {
  general: "自动匹配",
  "ai-visual": "AI 自由视觉",
  "kindergarten-classroom": "幼教课堂 · 绘本与观察",
  "teacher-training": "园本教研 · 问题与策略",
  "classroom-nature": "自然观察 · 探索与发现",
  "classroom-story": "故事表达 · 阅读与分享",
  "training-case": "案例研讨 · 观察与证据",
  "training-action": "行动复盘 · 实施与改进",
  "classroom-game": "游戏探索 · 观察与挑战",
  "training-workshop": "教研工作坊 · 证据与共创",
  swift: "简洁明快",
  standard: "标准清晰",
  momentum: "活力节奏",
  modern: "现代简约",
  executive: "清晰专业",
  dynamic: "灵动多彩",
};

function readOutlineQueryOptions() {
  if (typeof window === "undefined") {
    return { templateId: null as string | null, createMode: "topic" as const };
  }
  const params = new URLSearchParams(window.location.search);
  const templateId = params.get("template")?.trim() || null;
  const mode = params.get("mode")?.trim();
  return {
    templateId,
    createMode: mode === "template" ? ("template" as const) : ("topic" as const),
  };
}

function templateName(template: TemplateItem) {
  return (
    DISPLAY_NAMES[template.id] ??
    (/\?{2,}|�/.test(template.name) ? "通用模板" : template.name)
  );
}

function assetUrl(value?: string | null) {
  if (!value) return "";
  if (/^https?:\/\//i.test(value)) return value;
  const normalized = value.replace(/\\/g, "/");
  for (const prefix of ["/app_data/", "/static/"]) {
    const index = normalized.indexOf(prefix);
    if (index >= 0) return normalized.slice(index);
  }
  return normalized.startsWith("/") ? normalized : `/${normalized}`;
}

function isVisibleTemplate(item: TemplateItem) {
  return item.id !== DEFAULT_TEMPLATE_ID && item.id !== AI_VISUAL_TEMPLATE_ID;
}

function pickDefaultTemplate(templates: TemplateItem[]) {
  return (
    templates.find((item) => item.id === CLASSROOM_TEMPLATE_ID) ??
    templates.find((item) => item.id === "standard") ??
    templates.find((item) => isVisibleTemplate(item) && item.is_default !== false) ??
    templates.find(isVisibleTemplate)
  );
}

function splitTemplates(templates: TemplateItem[]) {
  const selectable = templates.filter(isVisibleTemplate);
  return {
    custom: selectable.filter((item) => item.is_default === false),
    builtin: selectable.filter((item) => item.is_default !== false),
  };
}

export function OutlineEditor({
  presentation,
  initial,
  initialPersisted = true,
  templates,
  streaming = false,
  status = "",
  activeSlideIndex = null,
  preferredTemplateId = null,
  createMode = "topic",
}: {
  presentation: Presentation;
  initial: PresentationOutline;
  initialPersisted?: boolean;
  templates: TemplateItem[];
  streaming?: boolean;
  status?: string;
  activeSlideIndex?: number | null;
  preferredTemplateId?: string | null;
  createMode?: "topic" | "template";
}) {
  const queryOptions = useMemo(() => readOutlineQueryOptions(), []);
  const resolvedCreateMode =
    createMode === "template" || queryOptions.createMode === "template"
      ? "template"
      : "topic";
  const preferred = preferredTemplateId || queryOptions.templateId || null;
  const recommendationUnavailable = presentation.generation_metadata?.selected_template === ""
    && Boolean(presentation.generation_metadata?.template_selection_reason);

  const [outline, setOutline] = useState(initial);
  const [selected, setSelected] = useState(0);
  const [template, setTemplate] = useState(preferred || "");
  const [stage, setStage] = useState<"outline" | "template">("outline");
  const [saving, setSaving] = useState(false);
  const [draftSaving, setDraftSaving] = useState(false);
  const [reviewBusy, setReviewBusy] = useState(false);
  const [savedSignature, setSavedSignature] = useState(() => initialPersisted ? outlineSignature(initial) : "");
  const [saveNotice, setSaveNotice] = useState("");
  const [aiEditing, setAiEditing] = useState<"polish" | "regenerate" | null>(null);
  const [templatePreviewOpen, setTemplatePreviewOpen] = useState(false);
  const previewRef = useRef<HTMLDialogElement>(null);
  const editorRef = useRef<HTMLTextAreaElement>(null);
  const [error, setError] = useState("");
  const [templateNotice, setTemplateNotice] = useState("");

  useEffect(() => {
    setOutline(initial);
    setSavedSignature(initialPersisted ? outlineSignature(initial) : "");
    if (streaming && typeof activeSlideIndex === "number") {
      setSelected(activeSlideIndex);
    }
  }, [initial, initialPersisted, streaming, activeSlideIndex]);

  useEffect(() => {
    if (recommendationUnavailable) {
      setTemplate("");
      setTemplateNotice(presentation.generation_metadata?.template_selection_reason || "请手动选择模板。");
      return;
    }
    if (templates.length === 0) return;
    if (preferred === AI_VISUAL_TEMPLATE_ID || (preferred && templates.some((item) => item.id === preferred))) {
      setTemplate(preferred);
      setTemplateNotice("");
      return;
    }

    if (preferred) {
      setTemplate("");
      setTemplateNotice(`“${DISPLAY_NAMES[preferred] || preferred}”当前不可用，请手动选择一个已加载的模板。`);
      return;
    }
    const fallback = pickDefaultTemplate(templates);
    if (!fallback) {
      setTemplate("");
      setTemplateNotice("暂无可用模板，请先在模板中心添加。");
      return;
    }

    setTemplate(fallback.id);
    setTemplateNotice("");
  }, [preferred, templates, recommendationUnavailable, presentation.generation_metadata?.template_selection_reason]);

  useEffect(() => {
    if (streaming) setStage("outline");
  }, [streaming]);

  useEffect(() => {
    if (!templatePreviewOpen) return;
    const previous = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = previous;
    };
  }, [templatePreviewOpen]);

  const slides = outline.slides;
  const draftSignature = useMemo(() => outlineSignature(outline), [outline]);
  const dirty = !streaming && draftSignature !== savedSignature;
  const isTraining = presentation.generation_metadata?.content_mode === "training";
  const selectedSafe = Math.min(selected, Math.max(0, slides.length - 1));
  const current = slides[selectedSafe] ?? { content: "" };
  const editingBlocked = streaming || saving || draftSaving || reviewBusy || Boolean(aiEditing);
  const editableContent = toEditableOutlineContent(current.content);
  const [pageTitle, ...bodyLines] = editableContent.split("\n");
  const pageBody = bodyLines.join("\n");
  const activity = current.content_contract?.interaction_type;
  const activityLabel = typeof activity === "string" ? ACTIVITY_LABELS[activity] : undefined;
  const images = Array.isArray(current.content_contract?.asset_contracts)
    ? current.content_contract.asset_contracts.filter((asset): asset is Record<string, unknown> =>
        Boolean(asset) && typeof asset === "object" && !Array.isArray(asset))
    : [];
  const warnings = teacherReviewMessages(presentation.generation_metadata?.quality_warning);
  const teacherNote = typeof current.content_contract?.teacher_note === "string"
    ? current.content_contract.teacher_note : "";
  const interactionInstruction = typeof current.content_contract?.interaction_instruction === "string"
    ? current.content_contract.interaction_instruction : "";
  const updateTeacherField = (key: "teacher_note" | "interaction_instruction", text: string) => {
    if (editingBlocked || showTemplateStage) return;
    setOutline((value) => ({ slides: value.slides.map((slide, index) => index === selectedSafe
      ? { ...slide, content_contract: { ...slide.content_contract, [key]: text } } : slide) }));
  };
  const title = useMemo(
    () => outlineTitle(slides[0]?.content ?? presentation.title ?? "演示文稿"),
    [slides, presentation.title],
  );
  const selectableTemplates = useMemo(
    () => templates.filter(isVisibleTemplate),
    [templates],
  );
  const availableTemplateIds = useMemo(
    () => new Set(templates.map((item) => item.id)),
    [templates],
  );
  const { custom, builtin } = useMemo(
    () => splitTemplates(templates),
    [templates],
  );
  const showTemplateStage =
    resolvedCreateMode === "template" && stage === "template" && !streaming;
  const templateIsActuallyAvailable =
    template === AI_VISUAL_TEMPLATE_ID || availableTemplateIds.has(template);
  const hasResolvedTemplate =
    Boolean(template) &&
    ![DEFAULT_TEMPLATE_ID, "auto"].includes(template) &&
    templateIsActuallyAvailable;
  const expectedSlides =
    presentation.n_slides > 0 ? presentation.n_slides : slides.length;
  const activeTitle =
    typeof activeSlideIndex === "number"
      ? outlineTitle(slides[activeSlideIndex]?.content ?? "")
      : "";

  const updateCurrent = (content: string) => {
    if (editingBlocked || showTemplateStage) return;
    setOutline((value) => ({
      slides: value.slides.map((slide, index) =>
        index === selectedSafe
          ? { ...slide, content }
          : slide,
      ),
    }));
  };

  useEffect(() => {
    if (!dirty) return;
    const protectDraft = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", protectDraft);
    return () => window.removeEventListener("beforeunload", protectDraft);
  }, [dirty]);

  const storedOutline = (): PresentationOutline => ({
    slides: outline.slides.map((slide) => ({
      ...slide, content: toStoredOutlineContent(toEditableOutlineContent(slide.content)),
    })),
  });

  const requirePageTitles = () => {
    const emptyIndex = slides.findIndex((slide) => !toEditableOutlineContent(slide.content).split("\n")[0]?.trim());
    if (emptyIndex === -1) return true;
    setSelected(emptyIndex);
    setError(`请先填写第 ${emptyIndex + 1} 页的标题。`);
    return false;
  };

  const acceptSavedOutline = (saved: PresentationOutline) => {
    setOutline(saved);
    setSavedSignature(outlineSignature(saved));
  };

  const saveDraft = async () => {
    if (editingBlocked || !dirty || !requirePageTitles()) return;
    setDraftSaving(true);
    setError("");
    setSaveNotice("");
    try {
      const saved = await api<PresentationOutline>(`/outlines/${presentation.id}`, {
        method: "PUT", body: JSON.stringify(storedOutline()),
      });
      acceptSavedOutline(saved);
      setSaveNotice("草稿已保存");
    } catch (cause) {
      setError(`草稿尚未保存：${localizeError(cause)}`);
    } finally {
      setDraftSaving(false);
    }
  };

  const showReviewSlide = (number: number) => {
    const index = number - 1;
    if (index < 0 || index >= outline.slides.length) return;
    setSelected(index);
    window.requestAnimationFrame(() => {
      const editor = editorRef.current;
      editor?.scrollIntoView({ behavior: "smooth", block: "center" });
      editor?.focus({ preventScroll: true });
    });
  };

  const rewriteCurrentWithAi = async (mode: "polish" | "regenerate") => {
    if (editingBlocked || !current.content) return;
    setAiEditing(mode);
    setError("");
    const isCover =
      current.content_contract?.classroom_role === "cover-scene";
    const action = isCover
      ? "润色本页封面：保留主题、目的和使用类型三层结构，不增加正文、案例或互动，不改变核心主题。除非原要求指定，不要套用来信、神秘信封、任务卡或寻找主角。"
      : mode === "polish"
        ? "润色并压缩本页：保持原意和事实，标题更明确，正文分层清楚，删除重复表达；可见中文控制在120字以内，并确保适合当前PPT版式。"
        : isTraining
          ? "重写当前教研页：保留主题、核心事实和配图对象，写出具体证据、改进动作或检验方法。"
          : "重写当前幼儿课堂页：沿用课程主题、前后页、真实对象、配图对象和既有答案。用儿童能理解的短句；互动只要求孩子做出能看到或听到的一个动作，不假设有音频、拖拽或自动判分，也不提前写出答案。";
    try {
      await api("/chat/message", {
        method: "POST",
        body: JSON.stringify({
          presentation_id: presentation.id,
          presentation_type: "standard",
          message:
            `${action}\n必须调用 updateOutline 工具，只替换零基索引 ${selectedSafe} 的大纲内容，` +
            `不要新增、删除或修改其他页面。\n当前内容：\n${current.content}`,
          attachments: [],
        }),
      });
      const generated = await api<PresentationOutline>(`/outlines/${presentation.id}`);
      const generatedContent = generated.slides[selectedSafe]?.content?.trim();
      if (!generatedContent || generatedContent === current.content.trim()) {
        throw new Error("AI 未返回新的本页内容，请重试。");
      }

      const visibleLines = toEditableOutlineContent(generatedContent)
        .split("\n")
        .map((line) => line.trim())
        .filter(Boolean);
      const titleLine = (visibleLines[0] || "未命名页面").replace(/^•\s*/, "");
      const pointLines = visibleLines.slice(1).map((line) => line.replace(/^•\s*/, ""));
      const oldContract = current.content_contract || {};
      const oldAssets = Array.isArray(oldContract.asset_contracts)
        ? oldContract.asset_contracts
        : [];
      const retainedAssets = oldAssets
        .filter(
          (asset): asset is Record<string, unknown> =>
            Boolean(asset) && typeof asset === "object",
        )
        .map((record) => {
          const audienceText = record.audience_text;
          return {
            ...record,
            audience_text:
              typeof audienceText === "string" && pointLines.includes(audienceText)
                ? audienceText
                : null,
          };
        });
      const nextContract = {
        ...oldContract,
        preserve_visible_copy: true,
        screen_title: titleLine,
        screen_points: pointLines,
        screen_instruction: null,
        visible_characters: visibleLines.join("").length,
        required_asset_semantics: retainedAssets
          .map((asset) => (asset as Record<string, unknown>).semantic_label)
          .filter((value): value is string => typeof value === "string"),
        asset_contracts: retainedAssets,
      };
      const nextOutline: PresentationOutline = {
        slides: outline.slides.map((slide, index) =>
          index === selectedSafe
            ? {
                ...slide,
                content: toStoredOutlineContent(generatedContent),
                content_contract: nextContract,
              }
            : slide,
        ),
      };
      const saved = await api<PresentationOutline>(`/outlines/${presentation.id}`, {
        method: "PUT",
        body: JSON.stringify(nextOutline),
      });
      acceptSavedOutline(saved);
      setSaveNotice("本页已更新，草稿已保存");
    } catch (cause) {
      setError(localizeError(cause));
    } finally {
      setAiEditing(null);
    }
  };

  const addSlide = () => {
    if (editingBlocked || showTemplateStage || slides.length >= 40) return;
    setOutline((value) => ({
      slides: [...value.slides, { content: "## 新页面" }],
    }));
    setSelected(slides.length);
  };

  const moveSlide = (delta: number) => {
    const next = selectedSafe + delta;
    if (editingBlocked || next < 0 || next >= slides.length) return;
    // Keep an actual course cover first; custom decks without a cover can reorder freely.
    if (slides[0]?.content_contract?.classroom_role === "cover-scene" && Math.min(next, selectedSafe) === 0) return;
    const reordered = [...slides];
    [reordered[next], reordered[selectedSafe]] = [reordered[selectedSafe]!, reordered[next]!];
    setOutline({ slides: reordered });
    setSelected(next);
  };

  const copySlide = () => {
    if (editingBlocked || current.content_contract?.activity_id || current.content_contract?.classroom_role === "cover-scene") return;
    setOutline({ slides: [...slides.slice(0, selectedSafe + 1), { ...current }, ...slides.slice(selectedSafe + 1)] });
    setSelected(selectedSafe + 1);
  };

  const removeSlide = () => {
    if (editingBlocked || showTemplateStage || outline.slides.length <= 1) return;
    setOutline((value) => ({
      slides: value.slides.filter((_, index) => index !== selectedSafe),
    }));
    setSelected((value) => Math.max(0, value - 1));
  };

  const prepareWithLayout = async (layoutId: string) => {
    if (editingBlocked || !requirePageTitles()) return;
    if (!layoutId || [DEFAULT_TEMPLATE_ID, "auto"].includes(layoutId)) {
      setError("自动模板匹配尚未完成，请重新选择一个可用模板。");
      return;
    }
    if (layoutId !== AI_VISUAL_TEMPLATE_ID && !availableTemplateIds.has(layoutId)) {
      setError("所选模板当前不可用，请重新选择一个已加载的模板。");
      return;
    }
    setSaving(true);
    setError("");
    try {
      const stored: PresentationOutline = {
        // content_contract is hidden machine metadata created by the kindergarten
        // planner. Preserve it while the teacher edits visible copy; otherwise
        // question/reveal locks, image semantics and teacher notes disappear just
        // before layout/asset generation.
        slides: outline.slides.map((slide) => ({
          ...slide,
          content: toStoredOutlineContent(toEditableOutlineContent(slide.content)),
        })),
      };
      const saved = await api<PresentationOutline>(`/outlines/${presentation.id}`, {
        method: "PUT",
        body: JSON.stringify(stored),
      });
      acceptSavedOutline(saved);
      setSaveNotice("草稿已保存");
      await api("/presentation/prepare", {
        method: "POST",
        body: JSON.stringify({
          presentation_id: presentation.id,
          outlines: saved.slides,
          layout: layoutId,
          title,
        }),
      });
      try {
        await api("/presentation/generate-slides/async", {
          method: "POST",
          body: JSON.stringify({ presentation_id: presentation.id }),
        });
      } catch {
        // The stream page still attaches to the worker if this call races.
      }
      location.href = `/presentations/${presentation.id}/edit?stream=true`;
    } catch (cause) {
      setError(localizeError(cause));
      setSaving(false);
    }
  };

  const goSelectTemplate = () => {
    if (editingBlocked) return;
    setError("");
    setStage("template");
  };

  const confirmTopic = async () => {
    await prepareWithLayout(template);
  };

  const renderTemplatePickCard = (item: TemplateItem) => {
    const thumbnail = assetUrl(item.thumbnail);
    const name = templateName(item);
    const selectedCard = template === item.id;
    return (
      <button
        type="button"
        key={item.id}
        className={`outline-template-card ${selectedCard ? "active" : ""}`}
        disabled={saving}
        onClick={() => {
          setTemplate(item.id);
          setTemplateNotice("");
          void prepareWithLayout(item.id);
        }}
      >
        <div className="outline-template-thumb">
          {thumbnail ? <img src={thumbnail} alt="" /> : <span>暂无预览</span>}
          <b>{item.layout_count} 种布局</b>
        </div>
        <div className="outline-template-copy">
          <strong>{name}</strong>
          <p>{item.description || "选择此模板进行排版生成"}</p>
        </div>
      </button>
    );
  };

  const coverFirst = slides[0]?.content_contract?.classroom_role === "cover-scene";
  const hasLinkedActivity = Boolean(current.content_contract?.activity_id);
  const isCoverPage = current.content_contract?.classroom_role === "cover-scene";
  const notesAvailable = slides.filter((slide) => typeof slide.content_contract?.teacher_note === "string"
    && Boolean(slide.content_contract.teacher_note.trim())).length;
  const titledPages = slides.filter((slide) => toEditableOutlineContent(slide.content).split("\n")[0]?.trim()).length;
  const pagesWithBody = slides.filter((slide) =>
    toEditableOutlineContent(slide.content).split("\n").slice(1).some((line) => line.trim())
  ).length;

  return <main className="outline-layout teaching-outline">
    <aside className="outline-sidebar">
      <header><a href="/"><ArrowLeftIcon />返回首页</a><b>大纲（{slides.length} 页）</b></header>
      <nav className="outline-list" aria-label="大纲页码">
        {slides.map((slide, index) => {
          const writing = streaming && activeSlideIndex === index;
          return <button
            className={`${index === selectedSafe ? "active" : ""} ${writing ? "writing" : ""}`}
            key={index}
            aria-current={index === selectedSafe ? "page" : undefined}
            title={outlineTitle(slide.content)}
            onClick={() => setSelected(index)}
          >
            <span>{String(index + 1).padStart(2, "0")}</span>
            <b>{outlineTitle(slide.content) || (writing ? "正在生成…" : "未命名页面")}</b>
          </button>;
        })}
        {streaming && slides.length === 0 && (
          <div className="outline-stream-hint">正在构思页面结构…</div>
        )}
      </nav>
      {!streaming && !showTemplateStage && (
        <button className="add-page" onClick={addSlide} disabled={editingBlocked || slides.length >= 40}><PlusIcon />添加一页</button>
      )}
    </aside>
    <section className="outline-canvas">
      {showTemplateStage ? (
        <>
          <header>
            <div>
              <h1>选择模板</h1>
              <p className="outline-stream-status">点选模板后将开始排版生成</p>
            </div>
            <div className="outline-actions">
              <button
                type="button"
                className="template-preview-link"
                disabled={saving}
                onClick={() => setStage("outline")}
              >
                返回大纲
              </button>
              <a
                className="template-preview-link"
                href={`${EDITOR_BASE}/custom-template`}
                target="_blank"
                rel="noreferrer"
              >
                上传新模板
              </a>
            </div>
          </header>
          <div className="outline-template-stage">
            <section>
              <h2>我的模板</h2>
              <p>老师自行上传，仅当前账号可见</p>
              <div className="outline-template-grid">
                <a
                  className="outline-template-upload"
                  href={`${EDITOR_BASE}/custom-template`}
                  target="_blank"
                  rel="noreferrer"
                >
                  <span>+</span>
                  <b>上传新模板</b>
                  <small>上传 PPTX 制作个人模板</small>
                </a>
                {custom.map(renderTemplatePickCard)}
              </div>
            </section>
            <section>
              <h2>内置模板</h2>
              <p>由平台提供，所有用户可见可用</p>
              <div className="outline-template-grid">
                {builtin.map(renderTemplatePickCard)}
              </div>
            </section>
          </div>
          {error && <div className="error-line">{error}</div>}
        </>
      ) : (
        <>
          <ol className="outline-steps" aria-label="课件制作进度">
            <li className="is-done"><span><WorkIcon kind="check" /></span>填写需求</li>
            <li aria-current="step"><span>2</span>编辑大纲</li>
            <li><span>3</span>生成课件</li>
          </ol>
          <header className="outline-workspace-header">
            <div className="outline-workspace-title">
              <h1><span className="outline-book-icon"><WorkIcon kind="book" /></span>{streaming ? "正在生成大纲" : "教学大纲"}</h1>
              {!streaming && <p className="outline-course-name">{title}</p>}
              {streaming && (
                <p className="outline-stream-status">
                  {status || "AI 正在逐页生成大纲"}
                </p>
              )}
              {!streaming && resolvedCreateMode === "template" && (
                <p className="outline-stream-status">大纲确认后，下一步选择模板进行排版</p>
              )}
            </div>
            <div className="outline-actions">
              {resolvedCreateMode === "topic" ? (
                <>
                  <label>
                    视觉风格
                    <select
                      value={template}
                      disabled={streaming || saving || template === AI_VISUAL_TEMPLATE_ID}
                      onChange={(event) => {
                        setTemplate(event.target.value);
                        setTemplateNotice("");
                        setError("");
                      }}
                    >
                      {template === AI_VISUAL_TEMPLATE_ID ? (
                        <option value={AI_VISUAL_TEMPLATE_ID}>AI 自由视觉</option>
                      ) : (
                        <>
                          {!hasResolvedTemplate && (
                            <option value="">
                              {streaming ? "正在自动匹配模板…" : "请选择可用模板…"}
                            </option>
                          )}
                          {selectableTemplates.map((item) => (
                            <option value={item.id} key={item.id}>
                              {templateName(item)}
                            </option>
                          ))}
                        </>
                      )}
                    </select>
                  </label>
                  <button
                    type="button"
                    className="template-preview-link"
                    onClick={() => setTemplatePreviewOpen(true)}
                  >
                    预览模板
                  </button>
                </>
              ) : null}
              {!streaming && <button type="button" className="template-preview-link outline-preview-action"
                onClick={() => previewRef.current?.showModal()}><WorkIcon kind="view" />预览大纲</button>}
            </div>
          </header>

          <div className="outline-workspace-grid">
          <div className="outline-writing-column">
          {streaming ? (
            <div className="outline-work-panel" role="status" aria-live="polite">
              <span className="outline-work-spinner" aria-hidden="true" />
              <div className="outline-work-copy">
                <strong>正在整理课堂内容</strong>
                <p>{status || "正在组织教学目标与页面结构…"}</p>
                <div className="outline-work-feed">
                  <span>已读取主题、年龄段和课堂要求</span>
                  <span>
                    {slides.length
                      ? `已展开 ${slides.length}${expectedSlides ? ` / ${expectedSlides}` : ""} 页大纲`
                      : "正在规划页面顺序与教学节奏"}
                  </span>
                  {typeof activeSlideIndex === "number" && (
                    <span>
                      正在写入第 {activeSlideIndex + 1} 页
                      {activeTitle && activeTitle !== "未命名页面" ? `：${activeTitle}` : ""}
                    </span>
                  )}
                  <span>完成后可逐页核对和编辑</span>
                </div>
              </div>
              <span className="outline-work-meta">
                {expectedSlides
                  ? `${Math.min(slides.length, expectedSlides)} / ${expectedSlides} 页`
                  : `${slides.length} 页`}
              </span>
            </div>
          ) : slides.length > 0 ? (
            <div className="outline-complete-banner">
              <div className="outline-complete-copy">
                <span className="outline-complete-icon"><WorkIcon kind="check" /></span>
                <strong>{!initialPersisted && dirty ? "已保留部分大纲" : "已生成大纲"}</strong>
                <p>核对投屏内容和讲稿后，即可生成课件</p>
              </div>
              <div className="outline-draft-tools">
                <div className="outline-draft-facts">
                  <span><WorkIcon kind="page" />共 {slides.length} 页</span>
                  <span><WorkIcon kind="edit" />可逐页编辑</span>
                </div>
                <span className="outline-save-state" role="status">{draftSaving ? "正在保存…" : dirty ? "有未保存的修改" : saveNotice || "当前内容已保存"}</span>
                <button type="button" className="outline-secondary-action" disabled={editingBlocked || !dirty}
                  onClick={() => void saveDraft()}>保存草稿</button>
              </div>
            </div>
          ) : null}

          <div className={`outline-editor-flat ${streaming && activeSlideIndex === selectedSafe ? "is-streaming" : ""}`}>
            <div className="page-meta">
              <b><span className="outline-page-icon"><WorkIcon kind="page" /></span>第 {selectedSafe + 1} 页</b>
              <span>{editableContent.length} 字</span>
              {activityLabel && <span className="outline-activity-label">{activityLabel}</span>}
              {streaming
                ? <span className="stream-badge">{activeSlideIndex === selectedSafe ? "正在写入" : "已生成"}</span>
                : <div className="outline-page-tools">
                    <button type="button" onClick={() => moveSlide(-1)} disabled={editingBlocked || hasLinkedActivity || selectedSafe <= (coverFirst ? 1 : 0)}>↑ 上移</button>
                    <button type="button" onClick={() => moveSlide(1)} disabled={editingBlocked || hasLinkedActivity || isCoverPage || selectedSafe >= slides.length - 1}>↓ 下移</button>
                    <button type="button" onClick={copySlide} disabled={editingBlocked || hasLinkedActivity || isCoverPage || slides.length >= 40}><CopyIcon />复制</button>
                    <button type="button" className="outline-delete-page" onClick={removeSlide} disabled={slides.length <= 1 || editingBlocked || isCoverPage || hasLinkedActivity}><TrashIcon />删除此页</button>
                  </div>}
            </div>
            <div className="outline-page-fields">
              <label><span>标题 <i aria-hidden="true">*</i></span><input aria-label="本页标题" value={pageTitle ?? ""} readOnly={editingBlocked}
                onChange={(event) => updateCurrent(`## ${event.target.value}\n${pageBody}`)} /></label>
              <label><span>屏幕内容</span><textarea ref={editorRef}
                aria-label={isTraining ? "教师课件正文" : "儿童屏幕内容"}
                value={pageBody} readOnly={editingBlocked} rows={Math.min(11, Math.max(4, bodyLines.length + 1))}
                onChange={(event) => updateCurrent(`## ${pageTitle ?? ""}\n${event.target.value}`)}
                placeholder={streaming ? "内容正在流入…" : "写下这一页要让孩子看到的内容"}
              /></label>
            </div>
            {!streaming && <div className="outline-page-rewrite">
              <button type="button" className="outline-secondary-action" disabled={editingBlocked}
                onClick={() => void rewriteCurrentWithAi("polish")}>{aiEditing === "polish" ? "正在精简…" : "精简本页"}</button>
              <button type="button" className="outline-secondary-action" disabled={editingBlocked}
                onClick={() => void rewriteCurrentWithAi("regenerate")}>{aiEditing === "regenerate" ? "正在重写…" : "重写本页"}</button>
            </div>}
          </div>
          {!streaming && current.content_contract && (
            <details className="outline-teacher-notes">
              <summary><WorkIcon kind="screen" /><span>{isTraining ? "讲解备注与研讨步骤（不投到课件正文）" : "教师讲稿与课堂操作（不会投到儿童屏幕）"}</span><WorkIcon kind="chevron" /></summary>
              <label>教师讲稿
                <textarea aria-label="教师讲稿" value={teacherNote} maxLength={12000} readOnly={editingBlocked}
                  onChange={(event) => updateTeacherField("teacher_note", event.target.value)} />
              </label>
              <label>课堂操作步骤
                <textarea aria-label="课堂操作步骤" value={interactionInstruction} maxLength={180} readOnly={editingBlocked}
                  onChange={(event) => updateTeacherField("interaction_instruction", event.target.value)} />
              </label>
            </details>
          )}
          {!streaming && images.length > 0 && <details className="outline-teacher-notes outline-assets">
            <summary><WorkIcon kind="image" /><span>本页配图要求 <small>{images.length} 项</small></span><WorkIcon kind="chevron" /></summary>
            <ol>{images.map((asset, index) => <li key={index}>
              <b>{String(asset.semantic_label ?? "配图")}</b>
              {typeof asset.description === "string" && <p>{asset.description}</p>}
            </li>)}</ol>
          </details>}
          {error && (
            <div className="error-line">
              {error}
              {/放不进|文字|容量|fit|layout/i.test(error) && !streaming ? (
                <button
                  type="button"
                  onClick={() => void rewriteCurrentWithAi("polish")}
                  disabled={Boolean(aiEditing)}
                >
                  AI 自动精简当前页
                </button>
              ) : null}
            </div>
          )}
          </div>
          {!streaming && slides.length > 0 && <aside className="outline-prep-column" aria-label="备课核对">
            <section className="outline-prep-summary">
              <h2><WorkIcon kind="shield" />大纲核对</h2>
              <ul>
                <li><span className="prep-check-symbol"><WorkIcon kind="check" /></span><span>课件页数</span><b>{slides.length} 页</b></li>
                <li><span className={`prep-check-symbol ${titledPages < slides.length ? "prep-check-pending" : ""}`}>{titledPages < slides.length ? "!" : <WorkIcon kind="check" />}</span>
                  <span>已填写标题</span><b>{titledPages} / {slides.length} 页</b></li>
                <li><span className={`prep-check-symbol ${pagesWithBody < slides.length ? "prep-check-pending" : ""}`}>{pagesWithBody < slides.length ? "!" : <WorkIcon kind="check" />}</span>
                  <span>已填写投屏内容</span><b>{pagesWithBody} / {slides.length} 页</b></li>
                <li><span className={`prep-check-symbol ${notesAvailable < slides.length ? "prep-check-pending" : ""}`}>{notesAvailable < slides.length ? "!" : <WorkIcon kind="check" />}</span>
                  <span>已写教师讲稿</span><b>{notesAvailable} / {slides.length} 页</b></li>
                <li><span className={`prep-check-symbol ${warnings.length ? "prep-check-pending" : ""}`}>{warnings.length ? "!" : <WorkIcon kind="check" />}</span>
                  <span>初稿提示</span><b>{warnings.length ? `${warnings.length} 项记录` : "暂无"}</b></li>
              </ul>
              {warnings.length > 0 && <details className="outline-warning-details">
                <summary>查看初稿核对事项</summary>
                <ul>{warnings.map((message) => {
                  const page = message.match(/^第 (\d+) 页/);
                  return <li key={message}>{page ? <button type="button" onClick={() => showReviewSlide(Number(page[1]))}>{message}</button> : message}</li>;
                })}</ul>
              </details>}
              {templateNotice && <p className="outline-template-notice">{templateNotice}</p>}
            </section>
            <ContentReviewPanel
              presentationId={presentation.id}
              draftSignature={draftSignature}
              savedSignature={savedSignature}
              dirty={dirty}
              disabled={saving || draftSaving || Boolean(aiEditing)}
              onBusyChange={setReviewBusy}
              onSelectSlide={showReviewSlide}
              primaryAction={<button type="button" className="outline-generate"
                aria-label={resolvedCreateMode === "topic" ? "确认生成" : undefined}
                disabled={editingBlocked || (resolvedCreateMode === "topic" && !hasResolvedTemplate)}
                onClick={resolvedCreateMode === "topic" ? () => void confirmTopic() : goSelectTemplate}>
                <WorkIcon kind="play" />{saving ? "正在准备…" : resolvedCreateMode === "topic" ? "生成课件" : "下一步：选择模板"}
              </button>}
              onApplied={(saved) => {
                acceptSavedOutline(saved);
                setSaveNotice("修订稿已采用并保存");
              }}
            />
          </aside>}
          </div>
        </>
      )}
    </section>
    <dialog ref={previewRef} className="outline-reading-dialog" aria-label="大纲预览">
      <header><h2>大纲预览</h2><button type="button" className="outline-secondary-action"
        onClick={() => previewRef.current?.close()}>返回编辑</button></header>
      <ol>{slides.map((slide, index) => <li key={index}>
        <h3>{outlineTitle(slide.content)}</h3>
        <p>{toEditableOutlineContent(slide.content).split("\n").slice(1).join("\n").trim()}</p>
      </li>)}</ol>
    </dialog>
    {templatePreviewOpen && (
      <div className="outline-template-modal" role="dialog" aria-modal="true" aria-label="模板预览">
        <div className="outline-template-modal-bar">
          <strong>模板预览</strong>
          <button type="button" onClick={() => setTemplatePreviewOpen(false)}>
            ← 返回大纲
          </button>
        </div>
        <iframe title="模板库预览" src="/templates?embed=outline-preview" />
      </div>
    )}
  </main>;
}
