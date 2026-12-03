import hashlib
import os
import time

import httpx
from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from api.auth.security import get_token_user_id
from api.database import get_db
from api.models import User
from api.posts import services as post_service
from api.posts.schemas import PostCreate, PostResponse, PostUpdate
from api.posts.services import PostServiceError
from api.messages import send_upload_notification


router = APIRouter(prefix="/posts", tags=["posts"])
bearer_scheme = HTTPBearer(auto_error=False)
MAX_IMAGE_SIZE = 5 * 1024 * 1024


def get_current_user(
	credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
	db: Session = Depends(get_db),
) -> User:
	if credentials is None:
		raise HTTPException(
			status_code=status.HTTP_401_UNAUTHORIZED,
			detail="Bearer token required",
			headers={"WWW-Authenticate": "Bearer"},
		)

	user_id = get_token_user_id(credentials.credentials)
	user = db.get(User, user_id)
	if user is None:
		raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User no longer exists")
	return user


def get_optional_user(
	credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
	db: Session = Depends(get_db),
) -> User | None:
	if credentials is None:
		return None

	user_id = get_token_user_id(credentials.credentials)
	user = db.get(User, user_id)
	if user is None:
		raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User no longer exists")
	return user


def _raise_service_error(error: PostServiceError) -> None:
	raise HTTPException(status_code=error.status_code, detail=str(error)) from error


def _serialize_post(post, user: User | None) -> PostResponse:
	response = PostResponse.model_validate(post)
	response.can_edit = bool(user and post.created_by_id == user.id)
	return response


@router.post("/image-upload")
async def upload_post_image(
	file: UploadFile = File(...),
	user: User = Depends(get_current_user),
):
	if user.organisation is None:
		raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="An organization is required to upload images.")
	if not file.content_type or not file.content_type.startswith("image/"):
		raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="File must be an image.")

	contents = await file.read(MAX_IMAGE_SIZE + 1)
	if len(contents) > MAX_IMAGE_SIZE:
		raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="Image must be no larger than 5 MB.")

	cloud_name = os.getenv("CLOUDINARY_CLOUD_NAME")
	api_key = os.getenv("CLOUDINARY_API_KEY")
	api_secret = os.getenv("CLOUDINARY_API_SECRET")
	if not all((cloud_name, api_key, api_secret)):
		raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Image uploads are not configured.")

	timestamp = int(time.time())
	folder = "julia/posts"
	params = f"folder={folder}&timestamp={timestamp}"
	signature = hashlib.sha1(f"{params}{api_secret}".encode()).hexdigest()
	upload_url = f"https://api.cloudinary.com/v1_1/{cloud_name}/image/upload"
	try:
		async with httpx.AsyncClient(timeout=30) as client:
			response = await client.post(
				upload_url,
				data={"api_key": api_key, "timestamp": timestamp, "folder": folder, "signature": signature},
				files={"file": (file.filename or "post-image", contents, file.content_type)},
			)
	except httpx.RequestError as error:
		raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Image upload service is unavailable.") from error

	if not response.is_success:
		raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Image upload failed.")
	try:
		image_url = response.json().get("secure_url")
	except ValueError:
		image_url = None
	if not isinstance(image_url, str) or not image_url.startswith("https://"):
		raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Image upload service returned an invalid URL.")
	return {"image_url": image_url}


@router.get("/", response_model=list[PostResponse])
def list_posts(
	db: Session = Depends(get_db),
	user: User | None = Depends(get_optional_user),
):
	return [_serialize_post(post, user) for post in post_service.list_posts(db)]


@router.get("/{post_id}", response_model=PostResponse)
def get_post(
	post_id: str,
	db: Session = Depends(get_db),
	user: User | None = Depends(get_optional_user),
):
	try:
		return _serialize_post(post_service.read_post(db, post_id), user)
	except PostServiceError as error:
		_raise_service_error(error)


@router.post("/", response_model=PostResponse, status_code=status.HTTP_201_CREATED)
def create_post(
	request: PostCreate,
	db: Session = Depends(get_db),
	user: User = Depends(get_current_user),
):
	try:
		post = post_service.create_post(db, request, user.id)
		try:
			send_upload_notification(post.organization, list(post.organisation.subscribed or []))
		except Exception:
			pass
		return _serialize_post(post, user)
	except PostServiceError as error:
		_raise_service_error(error)


@router.patch("/{post_id}", response_model=PostResponse)
def update_post(
	post_id: str,
	request: PostUpdate,
	db: Session = Depends(get_db),
	user: User = Depends(get_current_user),
):
	try:
		post = post_service.update_post(db, post_id, request, user.id)
		send_update_notifications(post_id, user.id)
		return _serialize_post(post, user)
	except PostServiceError as error:
		_raise_service_error(error)


@router.delete("/{post_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_post(
	post_id: str,
	db: Session = Depends(get_db),
	user: User = Depends(get_current_user),
):
	try:
		post_service.delete_post(db, post_id, user.id)
	except PostServiceError as error:
		_raise_service_error(error)
	return Response(status_code=status.HTTP_204_NO_CONTENT)
