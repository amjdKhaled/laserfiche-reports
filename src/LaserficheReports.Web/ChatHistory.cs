using System.Collections.Concurrent;
using System.Runtime.Versioning;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using LaserficheReports.Application.Interfaces;
using LaserficheReports.Infrastructure.Configuration;
using Microsoft.Extensions.Options;

namespace LaserficheReports.Web;

// Saved Reports conversations, kept on the server per account (2026-12-03). Until then chats lived in the
// browser under a key that held the sign-in generation, so every sign-in — and the silent one about every
// 30 minutes — opened an empty history, and signing out deleted it.
//
// Chats are files under %ProgramData%\LaserficheReports\chat-history: one folder per account (a hash of
// server, repository and Laserfiche user name, so no name shows on disk), one file per chat and an index
// for the side list. Files, not PostgreSQL, so history works on every install, including those without the
// document-text database.
internal sealed class ChatHistoryOptions
{
    public const string Section = "ChatHistory";
    public bool Enabled { get; set; } = true;
    /// <summary>false keeps only the questions: answers, tables and document names are not stored.</summary>
    public bool StoreResults { get; set; } = true;
    /// <summary>Chats not changed for this many days are deleted. 0 keeps them.</summary>
    public int RetentionDays { get; set; } = 90;
    /// <summary>The oldest chats beyond this number are deleted.</summary>
    public int MaxChatsPerUser { get; set; } = 200;
    public int MaxChatKilobytes { get; set; } = 2048;
    /// <summary>Empty: %ProgramData%\LaserficheReports\chat-history.</summary>
    public string Directory { get; set; } = string.Empty;
}

/// <summary>The account a chat belongs to. Always built on the server from the verified session, never from the browser.</summary>
internal sealed record ChatOwner(string Server, string Repository, string Username)
{
    // Computed on read: a stored value would be copied unchanged by `with`.
    public string Key => Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(string.Join('\n',
        Server.Trim().TrimEnd('/').ToLowerInvariant(), Repository.Trim().ToLowerInvariant(),
        Username.Trim().ToLowerInvariant())))).ToLowerInvariant();
}

internal sealed record ChatSummary(string Id, string Title, DateTimeOffset CreatedAt, DateTimeOffset UpdatedAt, string[] Questions);

internal sealed record StoredChat(string Id, string Title, DateTimeOffset CreatedAt, DateTimeOffset UpdatedAt,
    string Username, string Repository, JsonElement Messages);

/// <summary>A chat as the browser sent it, checked and reduced to what may be stored.</summary>
internal sealed record ChatInput(string Title, JsonElement Messages, string[] Questions)
{
    internal const int MaxMessages = 500;
    internal const int MaxTitle = 200;
    internal const int MaxQuestionInSummary = 300;
    internal const int MaxQuestionsInSummary = 50;
    private const string StoppedText = "تم إيقاف السؤال قبل اكتمال الإجابة.";

    internal static ChatInput? From(JsonElement body, ChatHistoryOptions options, out string? error)
    {
        error = null;
        if (Encoding.UTF8.GetByteCount(body.GetRawText()) > Math.Max(1, options.MaxChatKilobytes) * 1024L)
        { error = "too_large"; return null; }
        if (body.ValueKind != JsonValueKind.Object || !body.TryGetProperty("messages", out var messages) ||
            messages.ValueKind != JsonValueKind.Array || messages.GetArrayLength() > MaxMessages)
        { error = "invalid"; return null; }

        var kept = new JsonArray();
        var questions = new List<string>();
        foreach (var message in messages.EnumerateArray())
        {
            if (message.ValueKind != JsonValueKind.Object || !message.TryGetProperty("role", out var role) ||
                role.ValueKind != JsonValueKind.String || role.GetString() is not ("user" or "assistant"))
            { error = "invalid"; return null; }
            if (role.GetString() == "user")
            {
                var text = message.TryGetProperty("text", out var value) && value.ValueKind == JsonValueKind.String ? value.GetString()! : "";
                questions.Add(text);
                kept.Add(new JsonObject { ["role"] = "user", ["text"] = text });
                continue;
            }
            // A question still running is stored as stopped, so a reload never shows it waiting forever.
            if (message.TryGetProperty("pending", out var pending) && pending.ValueKind == JsonValueKind.True)
            {
                kept.Add(new JsonObject { ["role"] = "assistant", ["kind"] = "error", ["text"] = StoppedText });
                continue;
            }
            if (options.StoreResults) { kept.Add(JsonNode.Parse(message.GetRawText())); continue; }
            var withheld = new JsonObject { ["role"] = "assistant", ["kind"] = "withheld" };
            if (message.TryGetProperty("generatedAt", out var at) && at.ValueKind == JsonValueKind.String) withheld["generatedAt"] = at.GetString();
            kept.Add(withheld);
        }

        var title = body.TryGetProperty("title", out var given) && given.ValueKind == JsonValueKind.String ? given.GetString()!.Trim() : "";
        if (title.Length == 0) title = questions.FirstOrDefault(q => q.Trim().Length > 0)?.Trim() is { } first ? first[..Math.Min(45, first.Length)] : "محادثة";
        if (title.Length > MaxTitle) title = title[..MaxTitle];
        return new ChatInput(title, JsonSerializer.SerializeToElement(kept),
            questions.Where(q => q.Trim().Length > 0).Take(MaxQuestionsInSummary)
                .Select(q => q.Length > MaxQuestionInSummary ? q[..MaxQuestionInSummary] : q).ToArray());
    }
}

internal sealed class ChatHistoryStore(IOptionsMonitor<ChatHistoryOptions> options, ILogger<ChatHistoryStore> logger,
    TimeProvider? clock = null)
{
    private const string IndexFile = "index.json";
    private static readonly JsonSerializerOptions Json = new(JsonSerializerDefaults.Web);
    private readonly ConcurrentDictionary<string, SemaphoreSlim> locks = new();
    private readonly TimeProvider time = clock ?? TimeProvider.System;

    public ChatHistoryOptions Options => options.CurrentValue;

    private string Root => Options.Directory is { Length: > 0 } directory
        ? directory : Path.Combine(ReportsConfigPaths.ProgramDataDirectory, "chat-history");

    public Task<IReadOnlyList<ChatSummary>> ListAsync(ChatOwner owner, CancellationToken ct) => Locked<IReadOnlyList<ChatSummary>>(owner, async folder =>
    {
        var index = await ReadIndexAsync(folder, ct);
        if (Prune(folder, index)) await WriteJsonAsync(Path.Combine(folder, IndexFile), index, ct);
        return index.OrderByDescending(chat => chat.UpdatedAt).ToList();
    }, ct);

    public Task<StoredChat?> GetAsync(ChatOwner owner, Guid id, CancellationToken ct) => Locked(owner, async folder =>
    {
        var path = ChatPath(folder, id);
        return File.Exists(path) ? await ReadChatAsync(path, ct) : null;
    }, ct);

    public Task<DateTimeOffset> SaveAsync(ChatOwner owner, Guid id, ChatInput input, CancellationToken ct) => Locked(owner, async folder =>
    {
        EnsureRoot();
        Directory.CreateDirectory(folder);
        var index = await ReadIndexAsync(folder, ct);
        var now = time.GetUtcNow();
        var key = id.ToString("D");
        var position = index.FindIndex(chat => chat.Id == key);
        var created = position >= 0 ? index[position].CreatedAt : now;
        await WriteJsonAsync(ChatPath(folder, id),
            new StoredChat(key, input.Title, created, now, owner.Username, owner.Repository, input.Messages), ct);
        var summary = new ChatSummary(key, input.Title, created, now, input.Questions);
        if (position >= 0) index[position] = summary; else index.Add(summary);
        Prune(folder, index);
        foreach (var oldest in index.OrderByDescending(chat => chat.UpdatedAt).Skip(Math.Max(1, Options.MaxChatsPerUser)).ToList())
        {
            DeleteChatFile(folder, oldest.Id);
            index.Remove(oldest);
        }
        await WriteJsonAsync(Path.Combine(folder, IndexFile), index, ct);
        return now;
    }, ct);

    public Task<bool> DeleteAsync(ChatOwner owner, Guid id, CancellationToken ct) => Locked(owner, async folder =>
    {
        var index = await ReadIndexAsync(folder, ct);
        var key = id.ToString("D");
        var existed = File.Exists(ChatPath(folder, id)) | index.RemoveAll(chat => chat.Id == key) > 0;
        if (!existed) return false;
        DeleteChatFile(folder, key);
        await WriteJsonAsync(Path.Combine(folder, IndexFile), index, ct);
        return true;
    }, ct);

    public Task<int> DeleteAllAsync(ChatOwner owner, CancellationToken ct) => Locked(owner, async folder =>
    {
        var index = await ReadIndexAsync(folder, ct);
        if (!Directory.Exists(folder)) return 0;
        foreach (var file in Directory.EnumerateFiles(folder)) File.Delete(file);
        return index.Count;
    }, ct);

    internal void Failed(Exception error, string operation) =>
        logger.LogError(error, "Chat history {Operation} failed in {Root}.", operation, Root);

    private async Task<T> Locked<T>(ChatOwner owner, Func<string, Task<T>> work, CancellationToken ct)
    {
        var gate = locks.GetOrAdd(owner.Key, _ => new SemaphoreSlim(1, 1));
        await gate.WaitAsync(ct);
        try { return await work(Path.Combine(Root, owner.Key)); }
        finally { gate.Release(); }
    }

    // Removes chats past the retention period. Returns whether anything was removed.
    private bool Prune(string folder, List<ChatSummary> index)
    {
        if (Options.RetentionDays <= 0) return false;
        var cutoff = time.GetUtcNow().AddDays(-Options.RetentionDays);
        var expired = index.Where(chat => chat.UpdatedAt < cutoff).ToList();
        foreach (var chat in expired) { DeleteChatFile(folder, chat.Id); index.Remove(chat); }
        return expired.Count > 0;
    }

    private async Task<List<ChatSummary>> ReadIndexAsync(string folder, CancellationToken ct)
    {
        if (!Directory.Exists(folder)) return [];
        var path = Path.Combine(folder, IndexFile);
        if (File.Exists(path))
        {
            try
            {
                await using var stream = File.OpenRead(path);
                return await JsonSerializer.DeserializeAsync<List<ChatSummary>>(stream, Json, ct) ?? [];
            }
            catch (JsonException error) { logger.LogWarning(error, "Chat history index {Path} is unreadable; rebuilding it from the chats.", path); }
        }
        // No index (or a broken one): rebuild it from the chat files so no chat is lost.
        var rebuilt = new List<ChatSummary>();
        foreach (var file in Directory.EnumerateFiles(folder, "*.json"))
        {
            if (Path.GetFileName(file).Equals(IndexFile, StringComparison.OrdinalIgnoreCase)) continue;
            if (await ReadChatAsync(file, ct) is not { } chat) continue;
            var input = ChatInput.From(JsonSerializer.SerializeToElement(new { title = chat.Title, messages = chat.Messages }),
                new ChatHistoryOptions { MaxChatKilobytes = int.MaxValue / 1024 }, out _);
            rebuilt.Add(new ChatSummary(chat.Id, chat.Title, chat.CreatedAt, chat.UpdatedAt, input?.Questions ?? []));
        }
        if (rebuilt.Count > 0) await WriteJsonAsync(path, rebuilt, ct);
        return rebuilt;
    }

    private async Task<StoredChat?> ReadChatAsync(string path, CancellationToken ct)
    {
        try
        {
            await using var stream = File.OpenRead(path);
            return await JsonSerializer.DeserializeAsync<StoredChat>(stream, Json, ct);
        }
        catch (JsonException error)
        {
            logger.LogWarning(error, "Saved chat {Path} is unreadable and was skipped.", path);
            return null;
        }
    }

    private static string ChatPath(string folder, Guid id) => Path.Combine(folder, id.ToString("N") + ".json");

    private static void DeleteChatFile(string folder, string id)
    {
        if (Guid.TryParse(id, out var guid)) File.Delete(ChatPath(folder, guid));
    }

    // Written to a temporary file and moved over the old one, so a crash never leaves half a chat.
    private static async Task WriteJsonAsync<T>(string path, T value, CancellationToken ct)
    {
        var temporary = $"{path}.{Guid.NewGuid():N}.tmp";
        try
        {
            await using (var stream = File.Create(temporary)) await JsonSerializer.SerializeAsync(stream, value, Json, ct);
            File.Move(temporary, path, overwrite: true);
        }
        finally { if (File.Exists(temporary)) File.Delete(temporary); }
    }

    // The folder holds every account's answers, so it is closed to other local users: only SYSTEM,
    // Administrators and the site's own identity (the IIS application pool) may open it.
    private void EnsureRoot()
    {
        var root = Root;
        if (Directory.Exists(root)) return;
        Directory.CreateDirectory(root);
        if (!OperatingSystem.IsWindows()) return;
        try { Protect(root); }
        catch (SystemException error)
        {
            logger.LogWarning(error, "Could not limit access to {Root}; it keeps the permissions of its parent folder.", root);
        }
    }

    [SupportedOSPlatform("windows")]
    private static void Protect(string root)
    {
        var security = new DirectorySecurity();
        security.SetAccessRuleProtection(isProtected: true, preserveInheritance: false);
        var inherit = InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit;
        using var current = WindowsIdentity.GetCurrent();
        foreach (var sid in new[]
        {
            new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null),
            new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid, null),
            current.User!
        })
            security.AddAccessRule(new FileSystemAccessRule(sid, FileSystemRights.FullControl, inherit, PropagationFlags.None, AccessControlType.Allow));
        new DirectoryInfo(root).SetAccessControl(security);
    }
}

/// <summary>
/// /api/chats. Program.cs treats these like repository reads: a verified Laserfiche sign-in, Reports
/// allowed in the Admin Portal, and the page's own session generation, before any handler runs.
/// </summary>
internal static class ChatHistoryEndpoints
{
    internal const string UnavailableError = "chat_history_unavailable";
    internal const string UnavailableMessage = "تعذر الوصول إلى المحادثات المحفوظة حاليًا. يمكنك متابعة الأسئلة، لكنها قد لا تُحفظ.";

    internal static void MapChatHistory(this WebApplication app)
    {
        app.MapGet("/api/chats", (ChatHistoryStore store, IRepositoryContext repositories, ISessionCredentialStore sessions, CancellationToken ct) =>
            WithOwner(store, repositories, sessions, "list", owner => ListAsync(store, owner, ct), ct));
        app.MapGet("/api/chats/{id}", (string id, ChatHistoryStore store, IRepositoryContext repositories, ISessionCredentialStore sessions, CancellationToken ct) =>
            WithOwner(store, repositories, sessions, "read", owner => GetAsync(store, owner, id, ct), ct));
        // Saving and deleting are POSTs: IIS WebDAV, present on many servers, answers PUT and DELETE itself with
        // 405, and POST also gets Program.cs's same-origin check.
        app.MapPost("/api/chats/delete-all", (ChatHistoryStore store, IRepositoryContext repositories, ISessionCredentialStore sessions, CancellationToken ct) =>
            WithOwner(store, repositories, sessions, "delete-all", owner => DeleteAllAsync(store, owner, ct), ct));
        app.MapPost("/api/chats/{id}", (string id, JsonElement body, ChatHistoryStore store, IRepositoryContext repositories, ISessionCredentialStore sessions, CancellationToken ct) =>
            WithOwner(store, repositories, sessions, "save", owner => SaveAsync(store, owner, id, body, ct), ct));
        app.MapPost("/api/chats/{id}/delete", (string id, ChatHistoryStore store, IRepositoryContext repositories, ISessionCredentialStore sessions, CancellationToken ct) =>
            WithOwner(store, repositories, sessions, "delete", owner => DeleteAsync(store, owner, id, ct), ct));
    }

    internal static async Task<IResult> WithOwner(ChatHistoryStore store, IRepositoryContext repositories,
        ISessionCredentialStore sessions, string operation, Func<ChatOwner, Task<IResult>> action, CancellationToken ct)
    {
        var repository = await repositories.GetActiveRepositoryAsync(ct);
        var user = await sessions.TryGetSignedInUserAsync(ct);
        if (string.IsNullOrWhiteSpace(user) || string.IsNullOrWhiteSpace(repository.RepositoryId))
            return Results.Json(new { error = "session_identity_unverified", message = "تعذر التحقق من هوية حساب Laserfiche الحالي. سجّل الدخول مرة أخرى." },
                statusCode: StatusCodes.Status401Unauthorized);
        try { return await action(new ChatOwner(repository.ServerUrl, repository.RepositoryId, user)); }
        // UnauthorizedAccessException here is a folder permission, not an expired sign-in: Program.cs would
        // otherwise answer 401 and send the page through sign-in again.
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or System.Security.SecurityException)
        {
            store.Failed(error, operation);
            return Results.Json(new { error = UnavailableError, message = UnavailableMessage }, statusCode: StatusCodes.Status503ServiceUnavailable);
        }
    }

    internal static async Task<IResult> ListAsync(ChatHistoryStore store, ChatOwner owner, CancellationToken ct)
    {
        var options = store.Options;
        if (!options.Enabled) return Results.Ok(new { enabled = false, storeResults = false, chats = Array.Empty<ChatSummary>() });
        return Results.Ok(new { enabled = true, storeResults = options.StoreResults, chats = await store.ListAsync(owner, ct) });
    }

    internal static async Task<IResult> GetAsync(ChatHistoryStore store, ChatOwner owner, string id, CancellationToken ct)
    {
        // Another account's chat answers exactly like a missing one.
        if (!store.Options.Enabled || !Guid.TryParse(id, out var guid) || await store.GetAsync(owner, guid, ct) is not { } chat)
            return NotFound();
        return Results.Ok(new { id = chat.Id, title = chat.Title, createdAt = chat.CreatedAt, updatedAt = chat.UpdatedAt, messages = chat.Messages });
    }

    internal static async Task<IResult> SaveAsync(ChatHistoryStore store, ChatOwner owner, string id, JsonElement body, CancellationToken ct)
    {
        var options = store.Options;
        if (!options.Enabled)
            return Results.Json(new { error = "chat_history_disabled", message = "حفظ المحادثات غير مفعّل في هذا الخادم." }, statusCode: StatusCodes.Status409Conflict);
        if (!Guid.TryParse(id, out var guid)) return NotFound();
        if (ChatInput.From(body, options, out var problem) is not { } input)
            return problem == "too_large"
                ? Results.Json(new { error = "chat_too_large", message = "المحادثة أكبر من الحد المسموح بحفظه. ابدأ محادثة جديدة." }, statusCode: StatusCodes.Status413PayloadTooLarge)
                : Results.Json(new { error = "chat_invalid", message = "تعذر حفظ المحادثة: البيانات غير صالحة." }, statusCode: StatusCodes.Status400BadRequest);
        return Results.Ok(new { id = guid.ToString("D"), updatedAt = await store.SaveAsync(owner, guid, input, ct) });
    }

    internal static async Task<IResult> DeleteAsync(ChatHistoryStore store, ChatOwner owner, string id, CancellationToken ct) =>
        Guid.TryParse(id, out var guid) && await store.DeleteAsync(owner, guid, ct) ? Results.NoContent() : NotFound();

    internal static async Task<IResult> DeleteAllAsync(ChatHistoryStore store, ChatOwner owner, CancellationToken ct) =>
        Results.Ok(new { deleted = await store.DeleteAllAsync(owner, ct) });

    private static IResult NotFound() =>
        Results.Json(new { error = "chat_not_found", message = "المحادثة غير موجودة." }, statusCode: StatusCodes.Status404NotFound);
}
