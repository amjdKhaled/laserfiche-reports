using System.Globalization;
using System.Text;
using LaserficheReports.Application.Interfaces;
using LaserficheReports.Domain.Common;
using LaserficheReports.Domain.Entities;
using LaserficheReports.Web.Permissions;
using LaserficheReports.Domain.Exceptions;

namespace LaserficheReports.Web;

/// <summary>Validated, live tools. Search executes on the repository, never by walking its folders.</summary>
internal sealed class LiveRepositoryReportService(ILaserficheEntryService entries,
    ILaserficheSearchService searches, ILaserficheFieldDefinitionService fields,
    ILaserficheTemplateService templates, ILogger<LiveRepositoryReportService> logger, ILaserficheTagDefinitionService? tagDefinitions = null, AuditTrailSource? auditTrail = null, RecycleBinSource? recycleBin = null,
    ILaserfichePermissionVerifier? permissions = null, Microsoft.Extensions.Caching.Memory.IMemoryCache? cache = null,
    IRepositoryContext? repositories = null, ISessionCredentialStore? sessions = null, IConfiguration? configuration = null)
{
    private async Task<T> TargetedReadAsync<T>(int id, string kind, Func<Task<T>> read, CancellationToken ct)
    {
        try { return await read(); }
        catch (LaserficheException error) when (permissions != null && error.StatusCode is 403 or 404)
        { throw new PermissionVerificationException(await permissions.VerifyAsync(new(Id: id, Kind: kind, OperationForbidden: error.StatusCode == 403), ct)); }
    }

    internal const string Documents = "{LF:Name=\"*\", Type=D}";
    // Searches run as the signed-in user: author counted 49 documents where Admin counted all 444 (2026-10-28).
    // They never reach the recycle bin either: 11 of last week's 14 documents were deleted (2026-11-03).
    internal static string ScopeNote(bool entries = false, bool search = false)
    {
        var what = entries ? "العناصر" : "الوثائق";
        return $"يقتصر {(search ? "البحث" : "العدد")} على {what} التي لديك صلاحية الوصول إليها، ولا يشمل {what} المحذوفة.";
    }
    // Arabic counted nouns: «وثيقة واحدة»، «وثيقتان»، «7 وثائق»، «43 وثيقة»; the last two digits decide (2026-11-03).
    internal static string Counted(int count, bool entries = false, bool bold = true)
    {
        var (one, two, few, many, accusative) = entries
            ? ("عنصر واحد", "عنصران", "عناصر", "عنصر", "عنصرًا") : ("وثيقة واحدة", "وثيقتان", "وثائق", "وثيقة", "وثيقة");
        var tail = count % 100;
        var number = bold ? $"**{count}**" : count.ToString(CultureInfo.InvariantCulture);
        return count switch { 1 => one, 2 => two, _ => number + " " + (tail is >= 3 and <= 10 ? few : tail >= 11 ? accusative : many) };
    }
    // A field or template name may end in «*», the repository's mark for a required field («نوع الوثيقة*»،
    // «تاريخ المعاملة - م*»): inside [ ] it is part of the name. A value never carries one: it would be a wildcard.
    private static readonly char[] NameUnsafe = ['"', '{', '}', '[', ']', '?'];
    private static readonly char[] ValueUnsafe = ['"', '{', '}', '[', ']', '*', '?'];
    internal static string Term(string value, bool field = false)
    {
        if (string.IsNullOrWhiteSpace(value) || value.Length > 200 ||
            value.Any(char.IsControl) || value.IndexOfAny(field ? NameUnsafe : ValueUnsafe) >= 0 ||
            (field && value.Contains('\\')))
            throw new ArgumentException("اسم الحقل أو القالب أو قيمة البحث غير صالحة. استخدم الاسم والقيمة كما تظهر في Laserfiche.");
        return value.Replace("\\", "\\\\", StringComparison.Ordinal);
    }

    private IReadOnlyDictionary<int, LFFieldDefinition>? schema;
    private IReadOnlyList<LFTemplateDefinition>? templateSchema;
    private IReadOnlyList<LFTagDefinition>? tagSchema;
    private Task<IReadOnlyList<LFTagDefinition>> TagsAsync(CancellationToken ct) => tagSchema is not null
        ? Task.FromResult(tagSchema) : LoadTagsAsync(ct);
    private async Task<IReadOnlyList<LFTagDefinition>> LoadTagsAsync(CancellationToken ct) => tagSchema =
        tagDefinitions is null ? throw new InvalidOperationException("Tag definitions are unavailable.")
        : await tagDefinitions.GetTagDefinitionsAsync(ct);
    private static bool UsesTags(RepositoryFilter filter) => filter.Tag != null || (filter.Conditions?.Any(UsesTags) ?? false);
    private async Task<string[]?> FilterTagsAsync(RepositoryFilter filter, CancellationToken ct) =>
        UsesTags(filter) ? (await TagsAsync(ct)).Select(t => t.Name).ToArray() : null;
    private static bool UsesTemplate(RepositoryFilter filter) => filter.Field == "template" || (filter.Conditions?.Any(UsesTemplate) ?? false);
    private async Task<string[]?> FilterTemplatesAsync(RepositoryFilter filter, CancellationToken ct) =>
        UsesTemplate(filter) ? (await TemplatesAsync(ct)).Select(t => t.Name).ToArray() : null;

    private async Task<IReadOnlyList<LFTemplateDefinition>> TemplatesAsync(CancellationToken ct) => templateSchema ??= await templates.GetTemplateDefinitionsAsync(ct);
    private Task<IReadOnlyDictionary<int, LFFieldDefinition>> SchemaAsync(CancellationToken ct) => schema is null ? LoadSchemaAsync(ct) : Task.FromResult(schema);
    private async Task<IReadOnlyDictionary<int, LFFieldDefinition>> LoadSchemaAsync(CancellationToken ct) => schema = await fields.GetFieldDefinitionsAsync(ct);

    private async Task<IReadOnlyList<LFFieldValue>> EntryFieldsAsync(int id, CancellationToken ct, bool verifyTarget = true)
    {
        var values = verifyTarget
            ? await TargetedReadAsync(id, "all", () => entries.GetEntryFieldsAsync(id, ct), ct)
            : await entries.GetEntryFieldsAsync(id, ct);
        var definitions = schema ?? (values.Any(f => string.IsNullOrWhiteSpace(f.FieldName)) ? await SchemaAsync(ct) : null);
        return values.Select(value =>
        {
            var definition = definitions?.GetValueOrDefault(value.FieldDefinitionId);
            if (string.IsNullOrWhiteSpace(value.FieldName) && definition == null)
                throw new ArgumentException("تعذر ربط قيمة الحقل بتعريفه الحالي؛ لم أعرض قيمة ناقصة.");
            return definition == null ? value : value with { FieldName = definition.Name, FieldType = definition.FieldType, IsMultiValue = definition.IsMultiValue };
        }).ToArray();
    }

    private sealed record FieldResolution(string[] Preferred, string[] Equivalent);

    private async Task<FieldResolution> ResolveFieldsAsync(string question, CancellationToken ct)
    {
        var definitions = await SchemaAsync(ct);
        var names = definitions.Values.Select(f => f.Name).Where(n => !string.IsNullOrWhiteSpace(n))
            .Distinct(StringComparer.Ordinal).ToArray();
        var candidates = names.Where(n => ReportSupport.MatchesField(new FieldCondition(question, ""), n))
            .OrderByDescending(n => ReportSupport.MatchKey(n).Length).ToArray();
        if (candidates.Length == 0) throw new ArgumentException("لم أتعرف على الحقل المطلوب. اكتب اسمه الكامل كما يظهر في Laserfiche.");
        var longest = ReportSupport.MatchKey(candidates[0]);
        candidates = candidates.Where(n => ReportSupport.MatchKey(n) == longest).ToArray();
        var literal = question.Trim().TrimEnd('"', '\'', '«', '»');
        var exact = candidates.FirstOrDefault(n => literal.EndsWith(n, StringComparison.Ordinal));
        // Different IDs with the same name are one search field. If only spelling
        // differs and no literal name was supplied, search each authoritative name.
        return new FieldResolution((exact is null ? candidates : [exact]).Select(n => Term(n, true)).ToArray(),
            candidates.Select(n => Term(n, true)).ToArray());
    }

    internal const int MaxNamedFolders = 50;

    /// <summary>
    /// Folders whose name matches <paramref name="name"/> after Arabic spelling normalization
    /// (أ/ا، ة/ه، ى/ي). The search uses a single-character wildcard for those letters, then
    /// keeps only names that are equal after normalization.
    /// </summary>
    private async Task<IReadOnlyList<LFSearchResult>> FoldersNamedAsync(string name, CancellationToken ct)
    {
        var exact = Term(name.Trim());
        var pattern = FolderNamePattern(exact);
        var key = ReportSupport.MatchKey(name);
        async Task<IReadOnlyList<LFSearchResult>> FindAsync(string term)
        {
            var found = await searches.QueryAsync($"{{LF:Name=\"{term}\", Type=F}}", 1, MaxNamedFolders, cancellationToken: ct);
            if (found.TotalCount > MaxNamedFolders)
                throw new RepositoryScopeClarificationException($"يوجد أكثر من {MaxNamedFolders} مجلدًا بالاسم «{name}». حدد المسار أو اسمًا أدق.");
            return found.Items.Where(i => ReportSupport.MatchKey(i.Name) == key).ToArray();
        }
        var folders = await FindAsync(pattern);
        return folders.Count > 0 || pattern == exact ? folders : await FindAsync(exact);
    }

    internal static string FolderNamePattern(string term) =>
        string.Concat(term.Select(c => c is 'ا' or 'أ' or 'إ' or 'آ' or 'ة' or 'ه' or 'ى' or 'ي' ? '?' : c));

    public async Task<PagedResult<LFSearchResult>> SelectAsync(QueryPlan plan, IReadOnlyList<int> ids,
        bool readAll, CancellationToken ct)
    {
        plan.ValidateIntent();
        if (plan.Limit is < 1 or > 200 || ids.Count > 50 || ids.Any(id => id <= 0) || plan.FolderId is <= 0)
            throw new ArgumentException("نطاق الطلب غير صالح. حدد حتى 50 وثيقة وحجم نتائج بين 1 و200.");
        var expression = plan.Operation == "folders" || plan.EntryType == "folder" ? "{LF:Name=\"*\", Type=F}" :
            plan.EntryType == "all" ? "{LF:Name=\"*\", Type=DF}" : Documents;
        if (plan.Filters != null) expression += " & " + StructuredRepositoryQuery.Compile(plan.Filters, (await SchemaAsync(ct)).Values, RepositoryDates.Today(), tags: await FilterTagsAsync(plan.Filters, ct),
            templates: await FilterTemplatesAsync(plan.Filters, ct));
        if (ids.Count > 0) expression += " & (" + string.Join(" | ", ids.Select(id => $"{{LF:ID={id}}}")) + ")";
        string? requestedField = null;
        string? filterClause = null;
        string[] equivalentFields = [];
        if (plan.Field is not null)
        {
            var resolution = await ResolveFieldsAsync(plan.Field, ct);
            var resolvedFields = resolution.Preferred;
            equivalentFields = resolution.Equivalent;
            requestedField = resolvedFields.Length == 1 ? resolvedFields[0] : null;
            if (plan.Value is null) throw new ArgumentException("اكتب قيمة الحقل المطلوب.");
            var value = Term(plan.Value);
            var filters = resolvedFields.Select(name => $"{{[]:[{name}]=\"{value}\"}}").ToArray();
            filterClause = filters.Length == 1 ? filters[0] : "(" + string.Join(" | ", filters) + ")";
            expression += " & " + filterClause;
        }
        if (plan.Template is not null)
        {
            var definitions = await TemplatesAsync(ct);
            var template = definitions.SingleOrDefault(t => ReportSupport.MatchKey(t.Name) == ReportSupport.MatchKey(plan.Template))
                ?? throw new ArgumentException("القالب المطلوب غير موجود في المستودع الحالي.");
            expression += $" & {{[{Term(template.Name, true)}]:[]}}";
        }
        if (plan.Name is not null) expression += $" & {{LF:Name=\"{Term(plan.Name)}\", Type={(plan.EntryType == "folder" || plan.Operation == "folders" ? "F" : plan.EntryType == "all" ? "DF" : "D")}}}";
        if (plan.FolderName is not null)
        {
            if (plan.FolderId is not null) throw new ArgumentException("حدد المجلد بالاسم أو الرقم، لا بالاثنين.");
            // A folder name covers every folder with that name (e.g. a "الوارد" folder per department).
            var folders = await FoldersNamedAsync(plan.FolderName, ct);
            if (folders.Count == 0)
            {
                if (permissions != null)
                    throw new PermissionVerificationException(await permissions.VerifyAsync(new(Name: plan.FolderName, Kind: "folder"), ct));
                throw new RepositoryScopeClarificationException(
                    RepositorySuggestions.MissingFolder(plan.FolderName, (await SchemaAsync(ct)).Values.Select(f => f.Name)));
            }
            var scopes = new List<string>();
            foreach (var folder in folders)
                scopes.Add($"{{LF:Lookin=\"{Term(await entries.GetEntryPathAsync(folder.EntryId, ct))}\", Subfolders={(plan.IncludeSubfolders ? "Y" : "N")}}}");
            expression += " & " + (scopes.Count == 1 ? scopes[0] : "(" + string.Join(" | ", scopes) + ")");
        }
        if (plan.FolderId is int folderId)
        {
            var folder = await TargetedReadAsync(folderId, "folder", () => entries.GetEntryAsync(folderId, ct), ct);
            if (folder.EntryType is not (LFEntryType.Folder or LFEntryType.RecordSeries))
                throw new ArgumentException("الإدخال المحدد ليس مجلدًا.");
            var path = await entries.GetEntryPathAsync(folderId, ct);
            expression += $" & {{LF:Lookin=\"{Term(path)}\", Subfolders={(plan.IncludeSubfolders ? "Y" : "N")}}}";
        }
        if (plan.Operation is "created" or "modified")
        {
            string Date(string? text)
            {
                if (text == "today") return "now";
                if (!DateOnly.TryParseExact(text, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var date))
                    throw new ArgumentException("اكتب التاريخ بصيغة yyyy-MM-dd.");
                // ISO avoids workstation-dependent day/month order; verify server locale in acceptance testing.
                return date.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);
            }
            var start = Date(plan.From); var end = Date(plan.To);
            if (start != "now" && end != "now" && string.CompareOrdinal(start, end) > 0)
                throw new ArgumentException("تاريخ البداية يجب أن يسبق تاريخ النهاية.");
            var key = plan.Operation == "created" ? "Created" : "Modified";
            expression += start == end ? $" & {{LF:{key}=\"{start}\"}}" :
                $" & {{LF:{key}>=\"{start}\"}} & {{LF:{key}<=\"{end}\"}}";
        }
        if (plan.GroupBy is not null && plan.GroupBy != "template")
        {
            var resolvedFields = (await ResolveFieldsAsync(plan.GroupBy, ct)).Preferred;
            if (resolvedFields.Length != 1)
                throw new ArgumentException("حدد حقل التجميع من الأسماء الموجودة: " + string.Join("، ", resolvedFields));
            requestedField = resolvedFields[0];
        }
        var watch = System.Diagnostics.Stopwatch.StartNew();
        if (plan.GroupFields?.Length > 0 || plan.Metrics?.Length > 0 || plan.SortField != null || plan.Having != null || plan.Rollup != null)
            RepositoryAggregation.Validate(plan, (await SchemaAsync(ct)).Values);
        var projection = (plan.GroupFields ?? []).Select(g => g.Field).Concat((plan.Metrics ?? []).Select(m => m.Field).OfType<string>())
            .Concat(plan.SortField is null ? [] : new[] { plan.SortField }).Where(f => !StructuredRepositoryQuery.Builtins.Contains(f))
            .Select(f => StructuredRepositoryQuery.ResolveField(f, (schema ?? throw new InvalidOperationException("Schema not loaded.")).Values).Name).Distinct().ToArray();
        logger.LogDebug("Stage=COMPILED_SEARCH Expression={Expression}", expression);
        var result = await searches.QueryAsync(expression, readAll ? 1 : plan.Page, plan.Limit,
            Sort(plan), requestedField, readAll, ct, projection);
        // Only precise standalone lookups may fall back to the privileged verifier.
        // A filtered report with zero matches is not evidence of a missing named entry.
        if (permissions != null && result.Items.Count == 0 && plan.Filters == null && plan.Field == null &&
            plan.Template == null && plan.FolderId == null && plan.FolderName == null &&
            plan.Operation is "search" or "folders" && (ids.Count == 1 && plan.Name == null || ids.Count == 0 && plan.Name != null))
        {
            var kind = plan.EntryType == "all" ? "all" : plan.EntryType == "folder" || plan.Operation == "folders" ? "folder" : "document";
            var target = ids.Count == 1 ? new PermissionTarget(Id: ids[0], Kind: kind) :
                plan.Name!.StartsWith('\\') ? new PermissionTarget(Path: plan.Name, Kind: kind) : new PermissionTarget(Name: plan.Name, Kind: kind);
            throw new PermissionVerificationException(await permissions.VerifyAsync(target, ct));
        }
        if (plan.Filters is not null && result.IsTotalCountExact && result.TotalCount == 0)
        {
            var definitions = (await SchemaAsync(ct)).Values;
            var original = StructuredRepositoryQuery.Compile(plan.Filters, definitions, RepositoryDates.Today(), tags: await FilterTagsAsync(plan.Filters, ct),
                templates: await FilterTemplatesAsync(plan.Filters, ct));
            using var recoveryBudget = CancellationTokenSource.CreateLinkedTokenSource(ct);
            recoveryBudget.CancelAfter(TimeSpan.FromSeconds(300));
            var recovered = await RecoverTextValuesAsync(plan.Filters, expression, original, recoveryBudget.Token);
            var replacement = StructuredRepositoryQuery.Compile(recovered, definitions, RepositoryDates.Today(), tags: await FilterTagsAsync(recovered, ct),
                templates: await FilterTemplatesAsync(recovered, ct));
            if (replacement != original)
                result = await searches.QueryAsync(expression.Replace(" & " + original, " & " + replacement, StringComparison.Ordinal),
                    readAll ? 1 : plan.Page, plan.Limit, Sort(plan), requestedField, readAll, ct, projection);
        }
        if (filterClause is not null && result.IsTotalCountExact && result.TotalCount == 0)
            result = await ReadNormalizedMatchesAsync(expression, filterClause, equivalentFields, plan, readAll,
                plan.GroupBy is not null && plan.GroupBy != "template" ? requestedField : null, ct);
        logger.LogInformation("Stage=LASERFICHE Tool={Tool} DurationMs={DurationMs} TotalCount={TotalCount} Exact={Exact}",
            plan.Operation, watch.ElapsedMilliseconds, result.TotalCount, result.IsTotalCountExact);
        return result;
    }

    // Recover spelling variants from live field values, then let Laserfiche evaluate
    // the complete boolean tree. Never remove a condition to manufacture results.
    private async Task<RepositoryFilter> RecoverTextValuesAsync(RepositoryFilter filter,
        string expression, string original, CancellationToken ct)
    {
        if (filter.Conditions is { } children)
        {
            var recovered = new List<RepositoryFilter>();
            foreach (var child in children)
                recovered.Add(await RecoverTextValuesAsync(child, expression, original, ct));
            return filter with { Conditions = recovered.ToArray() };
        }
        if (filter.Operator != "equals" || filter.Field is null || filter.Value is null ||
            StructuredRepositoryQuery.Builtins.Contains(filter.Field)) return filter;
        var definition = StructuredRepositoryQuery.ResolveField(filter.Field, (await SchemaAsync(ct)).Values);
        if (StructuredRepositoryQuery.IsDate(definition.FieldType) || StructuredRepositoryQuery.IsNumber(definition.FieldType)) return filter;
        var presence = $"{{[]:[{Term(definition.Name, true)}]=\"*\"}}";
        var candidates = await searches.QueryAsync(expression.Replace(" & " + original, " & " + presence, StringComparison.Ordinal),
            1, 200, "id asc", definition.Name, true, ct);
        if (!candidates.IsTotalCountExact || candidates.HasNextPage || candidates.TotalCount != candidates.Items.Count)
            throw new ArgumentException("تعذر التحقق من كامل قيم الحقل؛ لم أعتبر النتائج صفرًا. حدد نطاقًا أضيق.");
        var variants = new HashSet<string>(StringComparer.Ordinal) { filter.Value };
        foreach (var item in candidates.Items)
        {
            var projected = item.Fields.Where(f => f.Name == definition.Name).ToArray();
            IEnumerable<string> values;
            if (projected.Length == 0 || projected.Any(f => f.HasMoreValues))
            {
                var full = (await EntryFieldsAsync(item.EntryId, ct)).Where(f => f.FieldName == definition.Name).ToArray();
                if (full.Length == 0) throw new ArgumentException("تعذر قراءة قيم الحقل للتحقق من النتائج.");
                values = full.SelectMany(f => f.Value is null ? Array.Empty<string>() : f.IsMultiValue ? f.Value.Split(", ") : new[] { f.Value });
            }
            else values = projected.SelectMany(f => f.Values);
            foreach (var value in values.Where(v => ReportSupport.MatchesValue(v, filter.Value)))
                variants.Add(value);
        }
        if (variants.Count == 1) return filter;
        if (variants.Count > 20) throw new ArgumentException("توجد صيغ كثيرة لقيمة الحقل؛ حدد القيمة كما تظهر في المستودع.");
        logger.LogInformation("Stage=FILTER_VALUE_RECOVERY VariantCount={VariantCount}", variants.Count);
        return new RepositoryFilter(Logic: "or", Conditions: variants.Select(v => filter with { Value = v }).ToArray());
    }

    private async Task<PagedResult<LFSearchResult>> ReadNormalizedMatchesAsync(string expression, string filterClause,
        string[] fieldNames, QueryPlan plan, bool readAll, string? groupField, CancellationToken ct)
    {
        using var budget = CancellationTokenSource.CreateLinkedTokenSource(ct);
        budget.CancelAfter(TimeSpan.FromSeconds(300));
        ct = budget.Token;
        var matches = new Dictionary<int, LFSearchResult>();
        foreach (var name in fieldNames)
        {
            // Search only populated instances of the requested field, preserving
            // every ID, template, folder, name and date restriction of the plan.
            var presence = expression.Replace(" & " + filterClause, $" & {{[]:[{name}]=\"*\"}}", StringComparison.Ordinal);
            var candidates = await searches.QueryAsync(presence, 1, 200,
                Sort(plan), name, true, ct);
            if (candidates.HasNextPage || !candidates.IsTotalCountExact)
                throw new ArgumentException("تعذر التحقق من جميع قيم الحقل. حدد نطاقًا أضيق وأعد المحاولة.");
            foreach (var item in candidates.Items)
            {
                var projected = item.Fields.Where(f => string.Equals(f.Name, name, StringComparison.Ordinal)).ToArray();
                if (projected.Length == 0)
                    throw new ArgumentException("لم يرجع Laserfiche قيم الحقل المطلوبة؛ تعذر تأكيد نتائج البحث.");
                var match = projected.Any(f => f.Values.Any(v => ReportSupport.MatchesValue(v, plan.Value!)));
                IReadOnlyList<LFFieldValue>? full = null;
                if (projected.Any(f => f.HasMoreValues))
                {
                    full = await EntryFieldsAsync(item.EntryId, ct);
                    match = full.Any(f => string.Equals(f.FieldName, name, StringComparison.Ordinal) &&
                        ReportSupport.MatchesValue(f.Value, plan.Value!, f.IsMultiValue));
                }
                if (!match) continue;
                var reportItem = item;
                if (groupField is not null)
                {
                    full ??= await EntryFieldsAsync(item.EntryId, ct);
                    var groupValues = full.Where(f => string.Equals(f.FieldName, groupField, StringComparison.Ordinal))
                        .Select(f => new LFSearchField(f.FieldName, [f.Value ?? ""], false)).ToArray();
                    if (groupValues.Length == 0)
                        throw new ArgumentException("تعذر الحصول على قيم حقل التجميع من Laserfiche.");
                    reportItem = item with { Fields = groupValues };
                }
                matches[item.EntryId] = reportItem;
            }
        }
        logger.LogInformation("Stage=FIELD_VALUE_CHECK FieldCount={FieldCount} MatchedCount={MatchedCount}",
            fieldNames.Length, matches.Count);
        return new PagedResult<LFSearchResult>
        {
            Items = (readAll ? matches.Values.AsEnumerable() : matches.Values.Skip((plan.Page - 1) * plan.Limit).Take(plan.Limit)).ToArray(),
            TotalCount = matches.Count, IsTotalCountExact = true, PageNumber = plan.Page, PageSize = plan.Limit,
            HasMore = !readAll && matches.Count > plan.Page * plan.Limit
        };
    }

    private async Task<PagedResult<LFSearchResult>> CompleteProjectionAsync(PagedResult<LFSearchResult> result, QueryPlan plan, CancellationToken ct)
    {
        var names = (plan.GroupFields ?? []).Select(g => g.Field).Concat((plan.Metrics ?? []).Select(m => m.Field).OfType<string>())
            .Concat(plan.SortField is null ? [] : new[] { plan.SortField }).Where(f => !StructuredRepositoryQuery.Builtins.Contains(f)).Distinct().ToArray();
        var items = result.Items.ToArray();
        await Parallel.ForEachAsync(Enumerable.Range(0, items.Length), new ParallelOptions { MaxDegreeOfParallelism = 4, CancellationToken = ct }, async (index, token) =>
        {
            var item = items[index];
            if (item.PageCount == null && ((plan.Metrics ?? []).Any(m => m.Field == "pageCount") || plan.SortField == "pageCount" || (plan.GroupFields ?? []).Any(g => g.Field == "pageCount")))
            {
                item = item with { PageCount = (await entries.GetEntryAsync(item.EntryId, token)).PageCount };
                if (item.PageCount == null) throw new ArgumentException("عدد الصفحات غير متاح لبعض الإدخالات؛ تعذر حسابه بدقة.");
                items[index] = item;
            }
            if (names.Any(n => !item.Fields.Any(f => f.Name == n && !f.HasMoreValues)))
            {
                var complete = await EntryFieldsAsync(item.EntryId, token);
                items[index] = item with { Fields = names.Select(n =>
                {
                    var f = complete.FirstOrDefault(f => f.FieldName == n);
                    return new LFSearchField(n, f?.Value is null ? [] : f.IsMultiValue ? f.Value.Split(", ") : [f.Value], false);
                }).ToArray() };
            }
        });
        return result with { Items = items };
    }

    private static string Sort(QueryPlan plan) => plan.Operation switch
    {
        "latest_created" => "creationTime desc",
        "latest_modified" or "recent" => "lastModifiedTime desc",
        _ => plan.Sort ?? "id asc"
    };
    // Saudi time without the "+03:00" suffix, whatever offset Laserfiche returned the date in (2026-10-28).
    internal static string Date(DateTimeOffset? date) => date is DateTimeOffset value
        ? TimeZoneInfo.ConvertTimeBySystemTimeZoneId(value, "Asia/Riyadh").ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture) : "غير متاح";
    // Laserfiche counts image pages only: a document held as an electronic file (PDF, Word) reports 0.
    // "—" remains only for folders and entries whose details could not be read.
    internal static string Pages(int? pages, bool electronicFile) => pages is not int count ? "—"
        : count == 0 && electronicFile ? "0 · ملف إلكتروني" : count.ToString(CultureInfo.InvariantCulture);
    // The planner names built-in properties in English («created»); the reader sees the table's Arabic column names.
    internal static string FieldLabel(string? field) => field switch
    {
        "entryId" => "رقم الوثيقة", "name" => "اسم الوثيقة", "created" => "تاريخ الإنشاء", "modified" => "آخر تعديل",
        "template" => "القالب", "creator" => "المنشئ", "pageCount" => "عدد الصفحات", "extension" => "نوع الملف", _ => field ?? ""
    };
    private static readonly string[] ArabicDays = ["الأحد", "الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت"];
    private static readonly string[] ArabicMonths = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"];
    // «1 نوفمبر 2026م», or «الأحد 1 نوفمبر 2026م» with the weekday (2026-11-03).
    internal static string ArabicDate(DateOnly date, bool weekday = false) => (weekday ? ArabicDays[(int)date.DayOfWeek] + " " : "") +
        string.Create(CultureInfo.InvariantCulture, $"{date.Day} {ArabicMonths[date.Month - 1]} {date.Year}م");
    // An inclusive date range in words: one day, a whole month or year, or «من الأحد … إلى السبت …».
    internal static string ArabicSpan(DateOnly first, DateOnly last) =>
        first == last ? "يوم " + ArabicDate(first, true)
        : first.Day == 1 && last == first.AddMonths(1).AddDays(-1) ? string.Create(CultureInfo.InvariantCulture, $"خلال شهر {ArabicMonths[first.Month - 1]} {first.Year}م")
        : first.DayOfYear == 1 && last == first.AddYears(1).AddDays(-1) ? string.Create(CultureInfo.InvariantCulture, $"خلال عام {first.Year}م")
        : "من " + ArabicDate(first, true) + " إلى " + ArabicDate(last, true);
    // A period bound as the first or last day it lets through; a week is planned as from_period & before_period.
    private static DateOnly? LowerBound(RepositoryFilter node) => node.Period is null || node.Conditions != null ? null
        : node.Operator switch { "from_period" => node.Period.Bounds().Start, "after_period" => node.Period.Bounds().End, _ => null };
    private static DateOnly? UpperBound(RepositoryFilter node) => node.Period is null || node.Conditions != null ? null
        : node.Operator switch { "before_period" => node.Period.Bounds().Start.AddDays(-1), "through_period" => node.Period.Bounds().End.AddDays(-1), _ => null };
    // The criteria line in formal Arabic (2026-11-03): «تاريخ الإنشاء من الأحد 1 نوفمبر 2026م إلى السبت 7 نوفمبر 2026م»
    // replaced «من بداية الفترة 2026-11-01 إلى 2026-11-01 و … قبل الفترة 2026-11-08 إلى 2026-11-08», which read as two days.
    private static string SelectionSummary(QueryPlan plan)
    {
        string Label(string? field) => field is null || StructuredRepositoryQuery.Builtins.Contains(field) ? FieldLabel(field) : "«" + field + "»";
        string Period(RepositoryFilter node)
        {
            var period = node.Period!;
            var (start, end) = period.Bounds();
            var words = period.Day != null ? ArabicDate(start) : period.Month != null
                ? string.Create(CultureInfo.InvariantCulture, $"شهر {ArabicMonths[start.Month - 1]} {start.Year}م")
                : string.Create(CultureInfo.InvariantCulture, $"عام {start.Year}م");
            return node.Operator switch
            {
                "in_period" => ArabicSpan(start, end.AddDays(-1)), "before_period" => "قبل " + words,
                "from_period" => "ابتداءً من " + words, "through_period" => (period.Day != null ? "حتى " : "حتى نهاية ") + words,
                _ => (period.Day != null ? "بعد " : "بعد نهاية ") + words
            };
        }
        string Leaf(RepositoryFilter node)
        {
            if (node.Tag != null) return (node.Operator == "not_tag" ? "لا تحمل الوسم «" : "تحمل الوسم «") + node.Tag + "»";
            if (node.Field == "template" && node.Operator is "is_empty" or "is_not_empty")
                return node.Operator == "is_empty" ? "وثائق غير مرتبطة بقالب" : "وثائق مرتبطة بقالب";
            if (node.Period != null) return FieldLabel(node.Field) + " " + Period(node);
            static DateOnly? Literal(string? value) => DateOnly.TryParseExact(value, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var date) ? date : null;
            var date = node.Operator?.StartsWith("date_", StringComparison.Ordinal) == true || node.Relative != null || node.UpperRelative != null ||
                node.Field is "created" or "modified" || Literal(node.Value) != null;
            // Dates in words, numbers as they are, text in «».
            string Value(string? literal, RelativeDate? relative, bool quoted = false) =>
                relative != null ? ArabicDate(RepositoryDates.Resolve(relative, RepositoryDates.Today()))
                : Literal(literal) is DateOnly day ? ArabicDate(day) : quoted ? "«" + literal + "»" : literal ?? "";
            var first = Value(node.Value, node.Relative);
            return Label(node.Field) + " " + node.Operator switch
            {
                "equals" => date ? "في " + first : "يساوي " + Value(node.Value, null, true),
                "not_equals" => date ? "ليس في " + first : "لا يساوي " + Value(node.Value, null, true),
                "less_than" or "date_before" => (date ? "قبل " : "أقل من ") + first,
                "greater_than" or "date_after" => (date ? "بعد " : "أكبر من ") + first,
                "less_or_equal" => (date ? "حتى " : "أقل من أو يساوي ") + first,
                "greater_or_equal" => (date ? "ابتداءً من " : "أكبر من أو يساوي ") + first,
                "contains" => "يحتوي على «" + node.Value + "»", "starts_with" => "يبدأ بـ«" + node.Value + "»",
                "is_empty" => "غير مُعبّأ", "is_not_empty" => "مُعبّأ",
                _ => (date ? "من " : "بين ") + first + (date ? " إلى " : " و") + Value(node.Upper, node.UpperRelative)
            };
        }
        // The conditions of an «and», nested «and»s flattened, with a lower and an upper period bound
        // on the same field read as one range.
        List<string> AllOf(RepositoryFilter group)
        {
            var nodes = new List<RepositoryFilter>();
            void Flatten(RepositoryFilter node)
            {
                if (node.Conditions is { } children && node.Logic != "or") foreach (var child in children) Flatten(child);
                else nodes.Add(node);
            }
            Flatten(group);
            var used = new HashSet<RepositoryFilter>(ReferenceEqualityComparer.Instance);
            var phrases = new List<string>();
            foreach (var node in nodes)
            {
                if (!used.Add(node)) continue;
                var partner = nodes.FirstOrDefault(other => !used.Contains(other) && other.Field == node.Field &&
                    (LowerBound(node) != null && UpperBound(other) != null || UpperBound(node) != null && LowerBound(other) != null));
                if (partner != null && (LowerBound(node) ?? LowerBound(partner)) is DateOnly first &&
                    (UpperBound(node) ?? UpperBound(partner)) is DateOnly last && first <= last)
                {
                    used.Add(partner);
                    phrases.Add(FieldLabel(node.Field) + " " + ArabicSpan(first, last));
                }
                else phrases.Add(Filter(node));
            }
            return phrases;
        }
        string Filter(RepositoryFilter node)
        {
            if (node.Conditions is not { } children) return Leaf(node);
            var phrases = node.Logic == "or" ? children.Select(Filter).ToList() : AllOf(node);
            return phrases.Count == 1 ? phrases[0] : "(" + string.Join(node.Logic == "or" ? " أو " : " و", phrases) + ")";
        }
        var parts = new List<string>();
        if (plan.FolderName != null || plan.FolderId != null)
            parts.Add((plan.FolderName != null ? "مجلد «" + plan.FolderName + "»" : "المجلد رقم " + plan.FolderId) +
                (plan.IncludeSubfolders ? " وجميع المجلدات الفرعية داخله" : " فقط، دون المجلدات الفرعية"));
        if (plan.Name != null) parts.Add("اسم الوثيقة: «" + plan.Name + "»");
        if (plan.Template != null) parts.Add("القالب: «" + plan.Template + "»");
        if (plan.Field != null) parts.Add(Label(plan.Field) + " يساوي «" + plan.Value + "»");
        if (plan.Filters != null) parts.AddRange(plan.Filters.Conditions != null && plan.Filters.Logic != "or" ? AllOf(plan.Filters) : [Filter(plan.Filters)]);
        // One condition stays on the line; several become a list.
        return parts.Count switch
        {
            0 => "", 1 => "نطاق البحث: " + ReportSupport.Cell(parts[0]) + "\n\n",
            _ => "نطاق البحث:\n" + string.Join("\n", parts.Select(part => "- " + ReportSupport.Cell(part))) + "\n\n"
        };
    }

    internal async Task<object> CatalogAsync(CancellationToken ct)
    {
        IReadOnlyList<LFTagDefinition> currentTags = [];
        var tagStatus = "unavailable";
        async Task ReadTagsAsync()
        {
            if (tagDefinitions is null) return;
            try { currentTags = await TagsAsync(ct); tagStatus = "complete"; }
            catch (Exception error) when (!ct.IsCancellationRequested && error is
                LaserficheReports.Domain.Exceptions.LaserficheException { StatusCode: 403 or 404 or 405 } or HttpRequestException)
            { logger.LogWarning("Stage=TAG_CATALOG Status=unavailable ErrorType={ErrorType}", error.GetType().Name); }
        }
        var tagTask = ReadTagsAsync();
        var schemaTask = SchemaAsync(ct);
        var templatesTask = TemplatesAsync(ct);
        await Task.WhenAll(schemaTask, templatesTask, tagTask);
        var definitions = await schemaTask;
        var templateDefinitions = await templatesTask;
        // Values disambiguate similarly named fields and calendar variants. This
        // bounded sample is never a count, a field-presence inventory or evidence
        // that a value absent from the sample is absent from the repository.
        var samples = new Dictionary<string, string[]>(StringComparer.Ordinal);
        var sampleStatus = "unavailable";
        using var sampleBudget = CancellationTokenSource.CreateLinkedTokenSource(ct);
        sampleBudget.CancelAfter(TimeSpan.FromSeconds(15));
        try
        {
            var recent = await searches.QueryAsync(Documents, 1, 8, "id desc", cancellationToken: sampleBudget.Token);
            var values = new IReadOnlyList<LFFieldValue>[Math.Min(8, recent.Items.Count)];
            await Parallel.ForEachAsync(Enumerable.Range(0, values.Length),
                new ParallelOptions { MaxDegreeOfParallelism = 4, CancellationToken = sampleBudget.Token },
                async (index, token) => values[index] = await EntryFieldsAsync(recent.Items[index].EntryId, token, verifyTarget: false));
            var known = definitions.Values.Select(f => f.Name).ToHashSet(StringComparer.Ordinal);
            samples = values.SelectMany(v => v).Where(v => known.Contains(v.FieldName) && !string.IsNullOrWhiteSpace(v.Value))
                .GroupBy(v => v.FieldName, StringComparer.Ordinal).ToDictionary(g => g.Key,
                    g => g.Select(v => v.Value!).Distinct(StringComparer.Ordinal).Take(3)
                        .Select(v => v[..Math.Min(80, v.Length)]).ToArray(), StringComparer.Ordinal);
            sampleStatus = "partial";
        }
        catch (Exception error) when (!ct.IsCancellationRequested && error is
            LaserficheReports.Domain.Exceptions.LaserficheException or HttpRequestException or OperationCanceledException)
        {
            logger.LogWarning("Stage=FIELD_SAMPLE Status=unavailable ErrorType={ErrorType}", error.GetType().Name);
        }
        // Values documents actually carry (owner decision N9, 2026-12-20): dynamic fields and old list entries.
        var used = new UsedFieldValues.Result(new Dictionary<string, string[]>(), "unavailable");
        try
        {
            var usedNames = UsedFieldValues.FieldNames(definitions.Values,
                configuration?.GetSection("Reports:ValueFields").Get<string[]>() ?? []);
            string? usedKey = null;
            if (repositories != null && sessions != null && await sessions.TryGetSignedInUserAsync(ct) is { } signedIn)
                usedKey = (await repositories.GetActiveRepositoryAsync(ct)).RepositoryId + ":" + signedIn.ToLowerInvariant();
            used = await UsedFieldValues.ReadAsync(searches, usedNames, cache, usedKey, ct);
        }
        catch (Exception error) when (!ct.IsCancellationRequested && error is
            LaserficheReports.Domain.Exceptions.LaserficheException or HttpRequestException or OperationCanceledException or ArgumentException)
        {
            logger.LogWarning("Stage=USED_VALUES Status=unavailable ErrorType={ErrorType}", error.GetType().Name);
        }
        var auditCatalog = auditTrail == null ? (object)new { status = "disabled" } : await auditTrail.CatalogAsync(ct);
        var recycleCatalog = recycleBin == null ? (object)new { status = "unavailable", reason = "قارئ السلة غير مهيأ." } : await recycleBin.CatalogAsync(ct);
        return new { recycleBin = recycleCatalog, auditTrail = auditCatalog, tool = "GetRepositorySchema", fields = definitions.Values
                .GroupBy(f => (f.Name, f.FieldType, f.IsMultiValue, f.IsRequired, f.Description)).Select(g => g.First())
                // List choices let the planner tie «تحت الإجراء» to the fields that offer it (2026-10-29).
                .Select(f => new { f.Name, f.FieldType, f.IsMultiValue, f.IsRequired, description = string.IsNullOrWhiteSpace(f.Description) ? null : f.Description[..Math.Min(f.Description.Length, 160)],
                    listValues = f.ListValues.Count == 0 ? null : f.ListValues.Where(v => !string.IsNullOrWhiteSpace(v)).Take(100).Select(v => v[..Math.Min(80, v.Length)]).ToArray(),
                    usedValues = used.Values.TryGetValue(f.Name, out var usedValues) && usedValues.Length > 0 ? usedValues : null }).ToArray(),
            usedValueStatus = used.Status,
            capabilities = new { deletedEntries = "current_recycle_bin_via_recycleBin_status_permanent_deletion_history_via_auditTrail", volumeIntegrity = "requires_native_volume_verification_report",
                availability = "explicit_entry_ids_only_current_user_rights_404_does_not_prove_deletion" },
            fieldSamples = samples, sampleStatus, tags = currentTags.Select(t => new { t.Name, t.Description }).ToArray(), tagStatus,
            templates = templateDefinitions.Select(t => t.Name).ToArray(), entryProperties = StructuredRepositoryQuery.Builtins,
            tools = new[] { "SearchEntries", "AggregateEntries", "GetEntry", "GetEntryMetadata", "GetFolderContents", "GetTemplates", "GetRepositorySchema", "GetFolderInformation", "GetEntryAvailability", "GetAuditEvents", "GetRecycleBin", "GetOcrContent" } };
    }

    public async Task<ChatResult> CreateAsync(string repositoryId, QueryPlan plan, IReadOnlyList<int> ids,
        CancellationToken ct)
    {
        if (plan.Operation == "recycle_bin")
        {
            RecycleBinReport.Validate(plan);
            return RecycleBinReport.Build(await (recycleBin ?? throw new RecycleBinException("قارئ السلة غير مهيأ.")).ReadAsync(ct), repositoryId, plan);
        }
        if (plan.Operation == "audit")
            return await AuditTrailReport.CreateAsync(auditTrail ?? throw new AuditTrailException("ربط Audit Trail غير مهيأ."), repositoryId, plan, ct);
        if (plan.Operation == "availability")
            return await EntryAvailabilityReport.CreateAsync(entries, repositoryId, plan, ids, ct, permissions);
        if (plan.Operation == "schema")
        {
            if (plan.Template != null) throw new ArgumentException("هذه الأداة تعرض تعريفات حقول المستودع؛ ربط الحقول بتعريف قالب بعينه غير متاح من عقد الخدمة الحالي.");
            var definitions = (await SchemaAsync(ct)).Values;
            if (plan.Field != null) definitions = [StructuredRepositoryQuery.ResolveField(plan.Field, definitions)];
            return new ChatResult($"# حقول المستودع الحالية\n\nعدد الحقول: {definitions.Count()}\n\n| الحقل | النوع | متعدد القيم | إلزامي |\n| --- | --- | --- | --- |\n" + string.Join("\n", definitions.Select(f => $"| {ReportSupport.Cell(f.Name)} | {ReportSupport.Cell(f.FieldType)} | {f.IsMultiValue} | {f.IsRequired} |")), []);
        }
        if (plan.Operation == "folder_information")
        {
            if (plan.FolderId is not int folderId) throw new ArgumentException("حدد رقم المجلد.");
            var folder = await TargetedReadAsync(folderId, "folder", () => entries.GetEntryAsync(folderId, ct), ct);
            if (folder.EntryType is not (LFEntryType.Folder or LFEntryType.RecordSeries)) throw new ArgumentException("الإدخال ليس مجلدًا.");
            return new ChatResult($"المجلد {folderId}: {ReportSupport.Cell(folder.Name)}\nالمسار: {ReportSupport.Cell(string.IsNullOrWhiteSpace(folder.FullPath) ? await entries.GetEntryPathAsync(folderId, ct) : folder.FullPath)}", []) { RelatedEntryIds = [folderId] };
        }
        if (plan.Operation == "templates")
        {
            var list = await TemplatesAsync(ct);
            return new ChatResult($"# قوالب المستودع\n\nعدد القوالب: {list.Count()}\n\n| رقم القالب | اسم القالب |\n| --- | --- |\n" +
                string.Join("\n", list.Select(t => $"| {t.Id} | {ReportSupport.Cell(t.Name)} |")), []);
        }
        if (plan.Operation == "metadata")
        {
            if (ids.Count == 0) throw new ArgumentException("حدد رقم الوثيقة المطلوبة.");
            if (ids.Count > 50 || ids.Any(id => id <= 0)) throw new ArgumentException("حدد حتى 50 إدخالًا صالحًا.");
            var sources = new Evidence[ids.Count];
            await Parallel.ForEachAsync(Enumerable.Range(0, ids.Count), new ParallelOptions { MaxDegreeOfParallelism = 4, CancellationToken = ct }, async (index, token) =>
            {
                var id = ids[index];
                var entry = await TargetedReadAsync(id, "all", () => entries.GetEntryAsync(id, token), token);
                var values = await EntryFieldsAsync(id, token);
                var path = string.IsNullOrWhiteSpace(entry.FullPath) ? await entries.GetEntryPathAsync(id, token) : entry.FullPath;
                sources[index] = new Evidence(id, entry.Name, path, null, 1,
                    $"الاسم: {entry.Name}\nالمسار: {path}\nالقالب: {entry.TemplateName}\nتاريخ الإنشاء: {entry.CreationTime}\nتاريخ التعديل: {entry.LastModifiedTime}\n" +
                    string.Join("\n", values.Select(f => $"{f.FieldName}: {f.Value}")), "laserfiche-metadata-live");
            });
            return new ChatResult(string.Join("\n\n", sources.Select(e => $"## الوثيقة {e.EntryId}\n\n" + e.Text)), sources)
                { RelatedEntryIds = ids.ToArray() };
        }
        var result = await SelectAsync(plan, ids, plan.CompleteListing || plan.CompleteCount || plan.Operation == "group" || plan.SortField != null, ct);
        if (plan.CompleteListing && (result.HasNextPage || !result.IsTotalCountExact || result.Items.Count != result.TotalCount))
            throw new ArgumentException("تعذر تحميل جميع الوثائق المطابقة؛ لم أعرض قائمة ناقصة على أنها كاملة.");
        if (plan.RequireUnique && (!result.IsTotalCountExact || result.TotalCount != 1))
            return new ChatResult("حدد رقم الوثيقة؛ الاسم يطابق أكثر من إدخال أو لم يمكن تحديد وثيقة واحدة.\n\n" + string.Join("\n", result.Items.Select(i => $"- {i.EntryId}: {ReportSupport.Cell(i.Name)}")), []);
        if (plan.GroupFields?.Length > 0 || plan.Metrics?.Length > 0 || plan.SortField != null || plan.Having != null || plan.Rollup != null)
            result = await CompleteProjectionAsync(result, plan, ct);
        if (plan.Operation == "group" && (plan.GroupFields?.Length > 0 || plan.Metrics?.Length > 0 || plan.GroupBy == null))
        {
            var aggregationWatch = System.Diagnostics.Stopwatch.StartNew();
            try { return RepositoryAggregation.Render(repositoryId, plan, result, (await SchemaAsync(ct)).Values, ids); }
            finally { logger.LogInformation("Stage=AGGREGATION DurationMs={DurationMs}", aggregationWatch.ElapsedMilliseconds); }
        }
        if (plan.SortField != null) result = RepositoryAggregation.SortPage(result, plan, (await SchemaAsync(ct)).Values);
        if (plan.Operation == "group")
        {
            if (result.HasNextPage) throw new InvalidOperationException("An aggregation requires all live search results.");
            if (plan.GroupBy != "template" && result.Items.Any(i => i.Fields.Count == 0 || i.Fields.Any(f => f.HasMoreValues)))
                throw new ArgumentException("حقل التجميع متعدد القيم ويحتاج نطاقًا أدق؛ لم أعرض أعدادًا ناقصة.");
            var groups = result.Items.GroupBy(i => plan.GroupBy == "template" ? i.TemplateName ?? "بدون قالب" :
                string.Join(", ", i.Fields.SelectMany(f => f.Values)) is { Length: > 0 } v ? v : "غير مذكور")
                .Select(g => new { Name = g.Key, Count = g.Count() }).OrderByDescending(g => g.Count).ToArray();
            var table = "# توزيع الوثائق\n\n| المجموعة | عدد الوثائق | النسبة |\n| --- | --- | --- |\n" +
                string.Join("\n", groups.Select(g => $"| {ReportSupport.Cell(g.Name)} | {g.Count} | {(result.Items.Count == 0 ? 0 : 100m * g.Count / result.Items.Count):F2}% |"));
            return new ChatResult(table, [], new AnswerScope("repository", repositoryId, result.Items.Count, 0, true,
                "حُسب التوزيع من نتائج البحث الحالية المتاحة لحسابك.", ids));
        }
        // Reuse search values. Only missing page counts require details, bounded to 4 calls. Counts
        // fill the column too: search results carry no page count, so the table showed only "—".
        var enriched = new LFSearchResult[result.Items.Count];
        var electronic = new bool[result.Items.Count];
        await Parallel.ForEachAsync(Enumerable.Range(0, result.Items.Count), new ParallelOptions { MaxDegreeOfParallelism = 4, CancellationToken = ct }, async (index, token) =>
        {
            var item = result.Items[index];
            if (item.PageCount is null && item.EntryType is not (LFEntryType.Folder or LFEntryType.RecordSeries))
            {
                try
                {
                    var detail = await entries.GetEntryAsync(item.EntryId, token);
                    item = item with { PageCount = detail.PageCount, FullPath = string.IsNullOrWhiteSpace(item.FullPath) ? detail.FullPath : item.FullPath };
                    electronic[index] = detail.FileSizeBytes > 0;
                }
                catch (LaserficheException error) when (permissions != null && error.StatusCode is 403 or 404)
                { throw new PermissionVerificationException(await permissions.VerifyAsync(new(Id: item.EntryId, Kind: "document", OperationForbidden: error.StatusCode == 403), token)); }
                catch (Exception error) when (!token.IsCancellationRequested && error is LaserficheReports.Domain.Exceptions.LaserficheException or HttpRequestException or OperationCanceledException)
                { logger.LogWarning("Page count unavailable EntryId={EntryId} ErrorType={ErrorType}", item.EntryId, error.GetType().Name); }
            }
            enriched[index] = item;
        });
        result = result with { Items = enriched };
        var evidence = result.Items.Select(i => new Evidence(i.EntryId, i.Name, i.FullPath, null, 1,
            $"الاسم: {i.Name}\nالمسار: {i.FullPath}", "laserfiche-metadata-live")).ToArray();
        var latest = plan.Operation is "latest_created" or "latest_modified";
        // Folder contents and folder listings name each row's type: a subfolder is not a document (2026-10-29).
        var withType = plan.EntryType is "all" or "folder" || plan.Operation == "folders";
        var by = plan.Operation == "latest_created" ? "تاريخ الإنشاء" : "تاريخ التعديل";
        var detail = latest ? result.Items.Count switch
            {
                0 => "لا توجد نتائج مطابقة للشروط الحالية.", 1 => $"أحدث وثيقة حسب {by}.", 2 => $"أحدث وثيقتين حسب {by}.",
                var shown => $"أحدث {Counted(shown)} حسب {by}."
            }
            : !result.IsTotalCountExact ? "تعذّر تحديد العدد الإجمالي للنتائج."
            : result.TotalCount == 0 ? "لا توجد نتائج مطابقة للشروط الحالية. " + ScopeNote(withType, search: true)
            : $"عدد النتائج: {Counted(result.TotalCount, withType)}. {ScopeNote(withType)}";
        if (!latest && result.HasNextPage)
        {
            var first = result.Items.Count switch
            {
                1 => "أول نتيجة", 2 => "أول نتيجتين",
                var shown => $"أول {shown} " + (shown % 100 is >= 3 and <= 10 ? "نتائج" : "نتيجة")
            };
            detail += result.IsTotalCountExact ? $" تُعرض {first} من أصل {result.TotalCount}." : $" تُعرض {first}، وتوجد نتائج أخرى غير معروضة.";
        }
        var tableRows = string.Join("\n", result.Items.Select((i, index) =>
            $"| {i.EntryId} | {ReportSupport.Cell(i.Name)} | " + (withType ? (i.EntryType is LFEntryType.Folder or LFEntryType.RecordSeries ? "مجلد" : "وثيقة") + " | " : "") +
            $"{Date(i.CreationTime)} | {Date(i.LastModifiedTime)} | {Pages(i.PageCount, electronic[index])} | [{index + 1}] |"));
        var emptyAdvice = "";
        if (result.IsTotalCountExact && result.TotalCount == 0 && plan.RequiresFilter)
        {
            var candidates = RepositorySuggestions.Closest(plan.Question ?? plan.Field ?? plan.Filters?.Field ?? "",
                (await SchemaAsync(ct)).Values.Select(f => f.Name));
            emptyAdvice = "\n\n" + (candidates.Length > 0
                ? "هل تقصد أحد هذه الحقول: " + string.Join("، ", candidates.Select(n => "«" + ReportSupport.Cell(n) + "»")) + "، أم تريد تعديل القيمة أو الفترة؟"
                : "هل تريد تعديل قيمة الحقل، أم الفترة، أم نطاق المجلد؟")
                + " هذه اقتراحات للتوضيح؛ لم أنفذ بحثًا بشروط بديلة.";
        }
        var header = withType ? "| رقم الإدخال | الاسم | النوع | تاريخ الإنشاء | آخر تعديل | عدد الصفحات | المرجع |\n| --- | --- | --- | --- | --- | --- | --- |\n"
            : "| رقم الوثيقة | اسم الوثيقة | تاريخ الإنشاء | آخر تعديل | عدد الصفحات | المرجع |\n| --- | --- | --- | --- | --- | --- |\n";
        var empty = "| — | لم يتم العثور على نتائج مطابقة | — | — | — | — |" + (withType ? " — |" : "");
        return new ChatResult("# " + ReportSupport.Cell(plan.Title ?? "تقرير المستودع") + "\n\n" + SelectionSummary(plan) + detail + "\n\n" + header +
            (result.Items.Count == 0 ? empty : tableRows) + emptyAdvice, evidence,
            new AnswerScope(ids.Count > 0 ? "selected-documents" : "repository", repositoryId,
                result.IsTotalCountExact ? result.TotalCount : result.Items.Count, evidence.Length,
                result.IsTotalCountExact && !result.HasNextPage, detail, ids))
            { RelatedEntryIds = evidence.Select(e => e.EntryId).ToArray() };
    }
}

internal sealed class RepositoryScopeClarificationException(string message) : ArgumentException(message);
