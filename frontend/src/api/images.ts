/** The address of a small copy of a cached image. `image` is the path the API supplied. */
export function thumbnail(image: string): string {
  return `${image}?size=thumbnail`
}
