using LaserficheReports.Application.Interfaces;

namespace LaserficheReports.Web;

/// <summary>
/// The repository picker on the sign-in card (2026-12-06): a list to choose from instead of a name to type,
/// and the Admin Portal's Reports answer for the chosen repository before the page leaves the open one.
/// Not under /api/session, so a slow Laserfiche or portal never holds the session gate, and not a
/// repository read, so an account refused in the open repository can still pick another.
/// </summary>
internal static class RepositoryPicker
{
    internal static void MapRepositoryPicker(this WebApplication app)
    {
        app.MapGet("/api/repository-picker/list", ListAsync);
        app.MapGet("/api/repository-picker/access", AccessAsync);
    }

    /// <summary>
    /// The server's repositories, the open one first. Signed out, or when Laserfiche does not answer,
    /// only the open repository (complete = false): the page never falls back to typing a name.
    /// </summary>
    internal static async Task<IResult> ListAsync(HttpContext http, IRepositoryContext repositories,
        ISessionCredentialStore sessions, ILaserficheRepositoryService service, ILoggerFactory loggerFactory,
        CancellationToken ct)
    {
        http.Response.Headers.CacheControl = "no-store";
        var active = await repositories.GetActiveRepositoryAsync(ct);
        IReadOnlyList<LaserficheReports.Domain.Entities.RepositoryInfo> found = [];
        var complete = false;
        if (await RepositoryReadSession.IsAuthorizedAsync(http, active, sessions, ct))
        {
            try
            {
                found = await service.ListRepositoriesAsync(ct);
                complete = true;
            }
            catch (Exception error) when (error is not OperationCanceledException)
            {
                loggerFactory.CreateLogger("LaserficheReports.RepositoryPicker")
                    .LogWarning("[RepositoryPicker] The repository list could not be read: {Reason}", error.Message);
            }
        }
        return Results.Ok(new { current = active.RepositoryId, complete, repositories = Entries(active.RepositoryId, found) });
    }

    internal static IReadOnlyList<PickerEntry> Entries(string current,
        IEnumerable<LaserficheReports.Domain.Entities.RepositoryInfo> found)
    {
        var entries = found
            .Where(r => ReportSessionEndpoints.ValidRepository(r.RepositoryId))
            .Select(r => new PickerEntry(r.RepositoryId.Trim(),
                string.IsNullOrWhiteSpace(r.RepositoryName) ? r.RepositoryId.Trim() : r.RepositoryName.Trim()))
            .DistinctBy(r => r.Id, StringComparer.OrdinalIgnoreCase)
            .ToList();
        var open = entries.FindIndex(r => string.Equals(r.Id, current, StringComparison.OrdinalIgnoreCase));
        var first = open >= 0 ? entries[open] : new PickerEntry(current, current);
        if (open >= 0) entries.RemoveAt(open);
        entries.Sort((a, b) => StringComparer.OrdinalIgnoreCase.Compare(a.Name, b.Name));
        if (ReportSessionEndpoints.ValidRepository(current)) entries.Insert(0, first);
        return entries;
    }

    /// <summary>
    /// allowed, denied or unavailable from the Admin Portal; allowed when the portal check is off.
    /// signed-out when there is no verified account yet: the Laserfiche sign-in then decides.
    /// </summary>
    internal static async Task<IResult> AccessAsync(string? repository, HttpContext http, IRepositoryContext repositories,
        ISessionCredentialStore sessions, CancellationToken ct)
    {
        http.Response.Headers.CacheControl = "no-store";
        var id = repository?.Trim();
        if (!ReportSessionEndpoints.ValidRepository(id))
            return Results.BadRequest(new { error = "repository", message = "اختر مستودعًا من القائمة." });
        var active = await repositories.GetActiveRepositoryAsync(ct);
        if (!await RepositoryReadSession.IsAuthorizedAsync(http, active, sessions, ct))
            return Results.Ok(new { repository = id, access = "signed-out" });
        var portal = http.RequestServices?.GetService<IPortalAccessClient>();
        if (portal is null || !portal.IsEnabled) return Results.Ok(new { repository = id, access = "allowed" });
        var user = await sessions.TryGetSignedInUserAsync(ct);
        var decision = string.IsNullOrWhiteSpace(user) ? PortalDecision.Denied : await portal.CheckAsync(id!, user, ct);
        return Results.Ok(new { repository = id, access = ReportsPortalGate.StatusOf(decision) });
    }

    internal sealed record PickerEntry(string Id, string Name);
}
