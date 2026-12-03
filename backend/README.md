# Julia Backend API

This directory contains the FastAPI backend for Julia. It accepts PDF uploads, stores extracted page text in Pinecone, and answers questions using retrieved text and Cohere.

## Requirements

- Python 3.10 or newer
- A Cohere API key
- A Pinecone API key and index
- For deployment: a Vercel account and the Vercel CLI, or a Git repository connected to Vercel

## Configuration

Create a `.env` file in this directory for local development:

```env
COHERE=your_cohere_api_key
PINECONE_API_KEY=your_pinecone_api_key
PINECONE_INDEX=your_pinecone_index_name
PINECONE_TEXT_FIELD=chunk_text
PINECONE_NAMESPACE=default
CLOUDINARY_CLOUD_NAME=your_cloud_name
CLOUDINARY_API_KEY=your_cloudinary_api_key
CLOUDINARY_API_SECRET=your_cloudinary_api_secret
```

The application reads these values when it starts. The configured index must have a text field with integrated embedding enabled; `PINECONE_TEXT_FIELD` must match that field (the current index uses `chunk_text`). Pinecone embeds uploaded pages and search queries using the index's configured model. Cloudinary credentials are used by the authenticated image upload endpoint; the API secret stays on the backend. Do not commit `.env` or put secret values in source control.

Authentication configuration:

```env
DATABASE_URL=postgresql+psycopg://user:password@host:5432/database
AUTH_SECRET_KEY=replace_with_a_long_random_secret
ACCESS_TOKEN_MINUTES=60
```

Configure `DATABASE_URL` with the PostgreSQL connection URL for local development and deployment. The `psycopg[binary]` driver is included in `requirements.txt`. Set `AUTH_SECRET_KEY` to a strong, persistent random secret in every environment; without it, a temporary key is generated at process startup and existing tokens become invalid after a restart. The `users` and `organisations` tables are created on application startup when they do not already exist. SQLAlchemy's `create_all` does not alter existing tables, so apply a database migration when changing an existing schema.

## Run Locally

From the `backend` directory, create and activate a virtual environment, then install the dependencies:

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Start the API with Uvicorn:

```powershell
python -m uvicorn api.main:app --reload --host 0.0.0.0 --port 8000
```

The API is available at `http://localhost:8000`. Interactive OpenAPI documentation is available at `http://localhost:8000/docs`; the health endpoint is `http://localhost:8000/`.

## Authentication API

Authentication is implemented in `api/auth/`, separately from the main route module. Passwords are stored as bcrypt hashes and are verified during login; they are never decrypted or returned. Successful registration and login return an access token and public user details.

### `POST /auth/register`

```json
{
	"first_name": "Ada",
	"second_name": "Lovelace",
	"email": "ada@example.com",
	"password": "at-least-8-characters"
}
```

Returns `201 Created` with `access_token`, `token_type`, and `user`. Existing email addresses return `409 Conflict`.

### `POST /auth/login`

```json
{
	"email": "ada@example.com",
	"password": "at-least-8-characters"
}
```

Returns the same response shape as registration. Incorrect credentials return `401 Unauthorized`.

### `GET /auth/me`

Returns the authenticated user's public details. Send the token in the `Authorization: Bearer <access_token>` header. Tokens expire after `ACCESS_TOKEN_MINUTES`.

## API Endpoints

### `GET /`

Health check. Returns a small JSON status response:

```json
{
	"name": "Hi mama",
	"status": "good!"
}
```

### `POST /uplaod`

Uploads a PDF as `multipart/form-data` using the field name `file`. The path is spelled `/uplaod` in the current backend, so clients must use that exact path. The endpoint extracts and embeds each non-empty page, then stores its text and source/page details in Pinecone vector metadata.

Example with curl:

```sh
curl -X POST http://localhost:8000/uplaod \
	-F "file=@document.pdf"
```

A successful response includes `status`, `filename`, and `chunks_stored`. Non-PDF files and PDFs with no extractable text are rejected.

### `POST /query`

Accepts a JSON object with a `message` string, embeds the question, retrieves up to two matching documents from Pinecone, and returns a Cohere-generated answer.

Request:

```json
{
	"message": "What does the document say about ...?"
}
```

Example:

```sh
curl -X POST http://localhost:8000/query \
	-H "Content-Type: application/json" \
	-d "{\"message\":\"Summarize the uploaded document\"}"
```

Response:

```json
{
	"answer": "The generated answer."
}
```

### `POST /posts/image-upload`

Uploads an image as authenticated `multipart/form-data` using the field name `file`. Images must be no larger than 5 MB. The backend signs the request with the Cloudinary credentials and returns the hosted URL:

```json
{
	"image_url": "https://res.cloudinary.com/..."
}
```

The post create and update endpoints store this URL in `image_url`, which is returned with the post and used by the frontend to render the image. Apply `migrations/0008_post_image_url.sql` to existing databases before deploying the schema change; it renames the old `image` column and preserves its values.

## Deploy to Vercel

The included `vercel.json` configures `api/main.py` as a Python serverless function and routes incoming paths to the FastAPI application. Deploy this backend as its own Vercel project with the **Root Directory** set to `backend`.

### Vercel Dashboard

1. Import the repository into Vercel and select the `backend` directory as the project root.
2. In the project settings, add these environment variables for the deployments you plan to use: `COHERE`, `PINECONE_API_KEY`, `PINECONE_INDEX`, `PINECONE_TEXT_FIELD`, `PINECONE_NAMESPACE`, `DATABASE_URL`, `AUTH_SECRET_KEY`, `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, and `CLOUDINARY_API_SECRET`.
3. Keep the framework preset as **Other**. The Vercel Python builder uses `vercel.json` and `requirements.txt`; no separate build command is needed.
4. Deploy the project. After deployment, check the deployment URL at `/` and open `/docs` to inspect the API.

### Vercel CLI

Install and authenticate the Vercel CLI, then run these commands from the `backend` directory:

```sh
npm install --global vercel
vercel login
vercel
```

On the first deployment, follow the prompts to link or create a project. Add the secrets to the linked Vercel project through **Project Settings > Environment Variables** (or `vercel env add`), and ensure they are enabled for the target environment. Deploy to production with:

```sh
vercel --prod
```

After changing environment variables in Vercel, redeploy so the new values are available to the function. Use the deployment URL in place of `http://localhost:8000` when calling the API.

## Notes

- CORS currently allows all origins. Restrict `allow_origins` in `api/main.py` to the frontend's deployed origin before using the API in production.
- Vercel functions are serverless. Treat Pinecone as the persistent store; do not rely on files written to the function's local filesystem to persist between requests.
- The upload route currently has the spelling `/uplaod`; changing it requires updating any frontend client that calls it.
