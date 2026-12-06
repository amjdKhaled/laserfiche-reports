using LaserficheReports.Application.Interfaces;
using LaserficheReports.Domain.Entities;

namespace LaserficheReports.Web;

internal static class ReportLinks
{
    internal static IReadOnlyList<string> Build(string baseUrl, string repository, IEnumerable<int> entries)
    {
        if (!Uri.TryCreate(baseUrl, UriKind.Absolute, out var uri) || uri.Scheme is not ("http" or "https") ||
            !string.IsNullOrEmpty(uri.UserInfo) || !string.IsNullOrEmpty(uri.Query) || !string.IsNullOrEmpty(uri.Fragment))
            throw new ArgumentException("اضبط Laserfiche:WebClientBaseUrl على عنوان Web Client مثل https://localhost/laserfiche.");
        var ids = entries.Where(id => id > 0).Distinct().ToArray();
        var prefix = baseUrl.TrimEnd('/') + "/Browse.aspx?db=" + Uri.EscapeDataString(repository) + "#?search=";
        // Bounded groups keep large inventories usable without opening hundreds of tabs.
        return ids.Chunk(500).Select(group => prefix + Uri.EscapeDataString(
            string.Join(" | ", group.Select(id => "{LF:ID=" + id.ToString(System.Globalization.CultureInfo.InvariantCulture) + "}")))).ToArray();
    }

    private static async Task<IReadOnlyList<LFSearchResult>?> AccessibleAsync(ILaserficheSearchService searches, int[] ids, CancellationToken ct)
    {
        var accessible = new List<LFSearchResult>();
        // Revalidate access live in bounded search batches instead of one GET per ID.
        foreach (var group in ids.Chunk(100))
        {
            var expression = "{LF:Name=\"*\", Type=DF} & (" + string.Join(" | ", group.Select(id => $"{{LF:ID={id}}}")) + ")";
            var live = await searches.QueryAsync(expression, 1, 100, readAll: true, cancellationToken: ct);
            if (live.HasNextPage || !live.IsTotalCountExact || !group.ToHashSet().SetEquals(live.Items.Select(i => i.EntryId))) return null;
            accessible.AddRange(live.Items);
        }
        return accessible;
    }

    /// <summary>One reference is checked with a direct entry read, not a search: on 2026-12-06 Laserfiche failed every
    /// search (task status Failed, no errors) after seven searches in two minutes, while entry reads kept working, and
    /// clicking a reference number showed «أرجع Laserfiche خطأ أثناء قراءة البيانات الحية». Null when the account cannot
    /// see the entry.</summary>
    internal static async Task<LFEntry?> SingleAsync(Func<int, CancellationToken, Task<LFEntry>> read, int id, CancellationToken ct)
    {
        try
        {
            var entry = await read(id, ct);
            return entry.Id == id ? entry : null;
        }
        catch (LaserficheReports.Domain.Exceptions.LaserficheException error) when (error.StatusCode is 403 or 404)
        {
            return null;
        }
    }

    internal static async Task<bool> ValidateAsync(ILaserficheSearchService searches, int[] ids, CancellationToken ct) =>
        await AccessibleAsync(searches, ids, ct) is not null;

    internal static string DiscoveredBaseUrl(string advertised)
    {
        if (string.IsNullOrWhiteSpace(advertised)) return "";
        if (!Uri.TryCreate(advertised, UriKind.Absolute, out var uri) ||
            uri.Scheme is not ("http" or "https") || !string.IsNullOrEmpty(uri.UserInfo))
            throw new ArgumentException("عنوان Web Client الذي أرجعه المستودع غير صالح.");
        // Repository discovery returns /laserfiche?repo=...; the entry link supplies
        // its own validated repository. Do not append Browse.aspx after the query.
        return new UriBuilder(uri) { Query = "", Fragment = "" }.Uri.GetLeftPart(UriPartial.Path).TrimEnd('/');
    }

    internal static string EntryUrl(string baseUrl, string repository, int id, bool folder = false)
    {
        if (id <= 0) throw new ArgumentException("رقم الوثيقة غير صالح.");
        _ = Build(baseUrl, repository, [id]); // Same URL configuration validation.
        return baseUrl.TrimEnd('/') + (folder ? "/Browse.aspx?db=" : "/DocView.aspx?db=") +
            Uri.EscapeDataString(repository) + (folder ? "#?id=" : "&id=") + id.ToString(System.Globalization.CultureInfo.InvariantCulture);
    }

    internal static void MapReportLinks(this WebApplication app)
    {
        app.MapPost("/api/reports/laserfiche-links", async (ReportLinkRequest request, IRepositoryContext repositories,
            ISessionCredentialStore sessions, ILaserficheSearchService searches, ILaserficheEntryService entries,
            ILaserficheRepositoryService repositoryService, IConfiguration config, ILoggerFactory loggerFactory, CancellationToken ct) =>
        {
            if (await sessions.TryGetSignedInUserAsync(ct) is null) return Results.Unauthorized();
            var repository = await repositories.GetActiveRepositoryAsync(ct);
            if (!string.Equals(request.RepositoryId, repository.RepositoryId, StringComparison.OrdinalIgnoreCase))
                return Results.Conflict(new { error = "افتح المستودع الخاص بالتقرير أولًا." });
            if (request.EntryIds is null || request.EntryIds.Length > 20000 || request.EntryIds.Any(id => id <= 0))
                return Results.BadRequest(new { error = "قائمة وثائق التقرير غير صالحة." });
            var ids = request.EntryIds.Distinct().ToArray();
            IReadOnlyList<(int Id, bool Folder)>? accessible;
            if (request.OpenSingle && ids.Length == 1)
                accessible = await SingleAsync(entries.GetEntryAsync, ids[0], ct) is { } entry
                    ? [(entry.Id, entry.EntryType == LFEntryType.Folder)] : null;
            else
                accessible = (await AccessibleAsync(searches, ids, ct))?.Select(i => (i.EntryId, i.EntryType == LFEntryType.Folder)).ToArray();
            if (accessible is null)
                return Results.BadRequest(new { error = "أحد عناصر التقرير لم يعد متاحًا في المستودع الحالي." });
            var baseUrl = config["Laserfiche:WebClientBaseUrl"];
            if (string.IsNullOrWhiteSpace(baseUrl))
            {
                try { baseUrl = DiscoveredBaseUrl((await repositoryService.GetRepositoryInfoAsync(ct)).WebClientUrl); }
                catch (LaserficheReports.Domain.Exceptions.LaserficheException error)
                { loggerFactory.CreateLogger("ReportLinks").LogWarning("Web Client discovery unavailable Status={Status}", error.StatusCode); }
            }
            if (string.IsNullOrWhiteSpace(baseUrl)) baseUrl = new Uri(repository.ServerUrl).GetLeftPart(UriPartial.Authority) + "/laserfiche";
            var urls = request.OpenSingle && accessible.Count == 1
                ? new[] { EntryUrl(baseUrl, repository.RepositoryId, accessible[0].Id, accessible[0].Folder) }
                : Build(baseUrl, repository.RepositoryId, ids);
            return Results.Ok(new { urls, documentCount = ids.Length });
        });
    }
}
internal sealed record ReportLinkRequest(string RepositoryId, int[] EntryIds, bool OpenSingle = false);
